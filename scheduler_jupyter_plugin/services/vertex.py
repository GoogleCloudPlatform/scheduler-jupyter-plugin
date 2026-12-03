# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.


import re

import json
from cron_descriptor import get_description

import google.oauth2.credentials as oauth2
from google.cloud import storage

from scheduler_jupyter_plugin.commons.constants import (
    CONTENT_TYPE,
    HTTP_STATUS_OK,
    HTTP_STATUS_FORBIDDEN,
    HTTP_STATUS_NO_CONTENT,
    REGION_ID_REGEXP,
)
from scheduler_jupyter_plugin.models.models import (
    DescribeVertexJob,
    DescribeBucketName,
    DescribeUpdateVertexJob,
)


class Client:
    def __init__(self, credentials, log, client_session):
        self.log = log
        if not (
            ("access_token" in credentials)
            and ("project_id" in credentials)
            and ("region_id" in credentials)
        ):
            self.log.exception("Missing required credentials")
            raise ValueError("Missing required credentials")
        self._access_token = credentials["access_token"]
        self.project_id = credentials["project_id"]
        self.region_id = credentials["region_id"]
        self.client_session = client_session

    def create_headers(self):
        return {
            "Content-Type": CONTENT_TYPE,
            "Authorization": f"Bearer {self._access_token}",
        }

    @staticmethod
    def _validate_region_id(region_id):
        """Validate a region ID before it is used to build a request URL."""
        if not region_id or not re.fullmatch(REGION_ID_REGEXP, region_id):
            raise ValueError(f"Invalid region ID: {region_id}")
        return region_id

    async def create_gcs_bucket(self, bucket_name):
        try:
            if not bucket_name:
                raise ValueError("Bucket name cannot be empty")
            credentials = oauth2.Credentials(token=self._access_token)
            storage_client = storage.Client(
                credentials=credentials, project=self.project_id
            )
            storage_client.create_bucket(bucket_name)
        except Exception as error:
            self.log.exception(f"Error in creating Bucket: {error}")
            raise IOError(f"Error in creating Bucket: {error}")

    async def upload_to_gcs(self, bucket_name, file_path, job_name):
        input_notebook = file_path.split("/")[-1]
        credentials = oauth2.Credentials(self._access_token)
        storage_client = storage.Client(
            credentials=credentials, project=self.project_id
        )
        bucket = storage_client.bucket(bucket_name)
        blob_name = None

        if "gs:" not in file_path:
            # uploading the input file
            blob_name = f"{job_name}/{input_notebook}"
            blob = bucket.blob(blob_name)
            blob.upload_from_filename(file_path)
            self.log.info(f"File {input_notebook} uploaded to gcs successfully")

            # creating json file containing the input file path
            metadata = {"inputFilePath": f"gs://{bucket_name}/{blob_name}"}
        else:
            metadata = {"inputFilePath": file_path}

        json_file_name = f"{job_name}.json"

        with open(json_file_name, "w") as f:
            json.dump(metadata, f, indent=4)

        # uploading json file containing the input file path
        json_blob_name = f"{job_name}/{json_file_name}"
        json_blob = bucket.blob(json_blob_name)
        json_blob.upload_from_filename(json_file_name)

        return blob_name if blob_name else file_path

    def _build_workbench_runtime(self, job):
        """Builds the workbenchRuntime image environment from the job request.

        Returns a dict with either a `vmImage` (project + image family, matching
        the Workbench "latest in a family" workflow) or a `customContainerImage`
        (repository + optional tag). When neither is set, an empty dict is
        returned so the service uses its default managed image.
        """
        workbench_runtime = {}
        if job.vm_image_project:
            vm_image = {"project": job.vm_image_project}
            if job.vm_image_family:
                vm_image["family"] = job.vm_image_family
            workbench_runtime["vmImage"] = vm_image
        elif job.custom_container_repository:
            container_image = {"repository": job.custom_container_repository}
            if job.custom_container_tag:
                container_image["tag"] = job.custom_container_tag
            workbench_runtime["customContainerImage"] = container_image
        return workbench_runtime

    def _build_shielded_instance_config(self, job):
        """Builds the Shielded VM config, or None when all options are disabled."""
        if (
            job.enable_secure_boot
            or job.enable_vtpm
            or job.enable_integrity_monitoring
        ):
            return {
                "enableSecureBoot": job.enable_secure_boot,
                "enableVtpm": job.enable_vtpm,
                "enableIntegrityMonitoring": job.enable_integrity_monitoring,
            }
        return None

    def _apply_execution_identity(self, notebook_execution_job, job):
        """Sets the execution identity on the notebook execution job in place.

        `executionUser` (end-user credentials, EUC) and `serviceAccount` are the
        two arms of the NotebookExecutionJob `execution_identity` oneof, so only
        one may be sent. Sending both leaves the service to pick a winner, which
        would silently run the notebook as an identity the user did not choose.
        `executionUser` wins when set, matching the UI where picking EUC clears
        the service account.
        """
        if job.execution_user:
            notebook_execution_job["executionUser"] = job.execution_user
        elif job.service_account:
            notebook_execution_job["serviceAccount"] = job.service_account

    async def create_schedule(self, job, file_path, bucket_name):
        try:
            self._validate_region_id(job.region)
            schedule_value = (
                "* * * * *" if job.schedule_value == "" else job.schedule_value
            )
            cron = (
                schedule_value
                if job.time_zone == "UTC"
                else f"TZ={job.time_zone} {schedule_value}"
            )
            machine_type = job.machine_type.split(" ", 1)[0]
            disk_type = job.disk_type.split(" ", 1)[0]

            # getting list of strings from UI, the api accepts dictionary, so converting it
            parameters = {
                param.split(":")[0]: param.split(":")[1] for param in job.parameters
            }

            notebook_source = (
                file_path if "gs://" in file_path else f"gs://{bucket_name}/{file_path}"
            )

            workbench_runtime = self._build_workbench_runtime(job)

            api_endpoint = f"https://{job.region}-aiplatform.googleapis.com/v1/projects/{self.project_id}/locations/{job.region}/schedules"
            headers = self.create_headers()
            payload = {
                "displayName": job.display_name,
                "cron": cron,
                "maxConcurrentRunCount": "1",
                "createNotebookExecutionJobRequest": {
                    "parent": f"projects/{self.project_id}/locations/{job.region}",
                    "notebookExecutionJob": {
                        "displayName": job.display_name,
                        "parameters": parameters,
                        "labels": {
                            "aiplatform.googleapis.com/colab_enterprise_entry_service": "workbench",
                        },
                        "customEnvironmentSpec": {
                            "machineSpec": {
                                "machineType": machine_type,
                                "acceleratorType": job.accelerator_type,
                                "acceleratorCount": job.accelerator_count,
                            },
                            "persistentDiskSpec": {
                                "diskType": disk_type,
                                "diskSizeGb": job.disk_size,
                            },
                            "networkSpec": {},
                        },
                        "gcsNotebookSource": {"uri": notebook_source},
                        "gcsOutputUri": job.cloud_storage_bucket,
                        "kernelName": job.kernel_name,
                        "workbenchRuntime": workbench_runtime,
                    },
                },
            }
            self._apply_execution_identity(
                payload["createNotebookExecutionJobRequest"]["notebookExecutionJob"],
                job,
            )
            shielded_instance_config = self._build_shielded_instance_config(job)
            if shielded_instance_config:
                payload["createNotebookExecutionJobRequest"]["notebookExecutionJob"][
                    "customEnvironmentSpec"
                ]["shieldedInstanceConfig"] = shielded_instance_config
            if job.max_run_count:
                payload["maxRunCount"] = job.max_run_count
            if job.start_time:
                payload["startTime"] = job.start_time
            if job.end_time:
                payload["endTime"] = job.end_time
            if job.network:
                payload["createNotebookExecutionJobRequest"]["notebookExecutionJob"][
                    "customEnvironmentSpec"
                ]["networkSpec"]["network"] = job.network
                payload["createNotebookExecutionJobRequest"]["notebookExecutionJob"][
                    "customEnvironmentSpec"
                ]["networkSpec"]["enableInternetAccess"] = "TRUE" if job.enable_public_ip else "FALSE"
            if job.subnetwork and job.network:
                payload["createNotebookExecutionJobRequest"]["notebookExecutionJob"][
                    "customEnvironmentSpec"
                ]["networkSpec"]["subnetwork"] = job.subnetwork

            if job.kms_key_name:
                payload["createNotebookExecutionJobRequest"]["notebookExecutionJob"][
                    "encryptionSpec"
                ] = {"kmsKeyName": job.kms_key_name}

            async with self.client_session.post(
                api_endpoint, headers=headers, json=payload
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    resp = await response.json()
                    return resp
                else:
                    self.log.exception("Error creating the schedule")
                    raise Exception(f"{response.reason} {await response.text()}")
        except Exception as e:
            self.log.exception(f"Error creating schedule: {str(e)}")
            raise Exception(f"Error creating schedule: {str(e)}")

    async def create_job_schedule(self, input_data):
        try:
            job = DescribeVertexJob(**input_data)
            storage_bucket = job.cloud_storage_bucket.split("//")[-1]

            if "gs://" in job.input_filename:
                input_filename = job.input_filename
            elif "gs:" in job.input_filename:
                input_filename = job.input_filename.replace("gs:", "gs://", 1)
            else:
                input_filename = job.input_filename

            file_path = await self.upload_to_gcs(
                storage_bucket, input_filename, job.display_name
            )
            res = await self.create_schedule(job, file_path, storage_bucket)
            return res
        except Exception as e:
            return {"error": str(e)}

    async def create_new_bucket(self, input_data):
        try:
            data = DescribeBucketName(**input_data)
            res = await self.create_gcs_bucket(data.bucket_name)
            return res
        except Exception as e:
            return {"error": str(e)}

    async def list_uiconfig(self, region_id):
        try:
            self._validate_region_id(region_id)
            uiconfig = []
            api_endpoint = f"https://{region_id}-aiplatform.googleapis.com/ui/projects/{self.project_id}/locations/{region_id}/uiConfig"

            headers = self.create_headers()
            async with self.client_session.get(
                api_endpoint, headers=headers
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    resp = await response.json()
                    if not resp:
                        return uiconfig
                    else:
                        if (
                            "notebookRuntimeConfig" in resp
                            and "machineConfigs" in resp["notebookRuntimeConfig"]
                        ):
                            for machineconfig in resp["notebookRuntimeConfig"][
                                "machineConfigs"
                            ]:
                                ramBytes_in_gb = round(
                                    int(machineconfig.get("ramBytes")) / 1000000000, 2
                                )
                                formatted_config = {
                                    "machineType": f"{machineconfig.get('machineType')} ({machineconfig.get('cpuCount')} CPUs, {ramBytes_in_gb} GB RAM)",
                                    "acceleratorConfigs": machineconfig.get(
                                        "acceleratorConfigs"
                                    ),
                                }
                                uiconfig.append(formatted_config)
                        return uiconfig
                elif response.status == HTTP_STATUS_FORBIDDEN:
                    resp = await response.json()
                    return resp
                else:
                    self.log.exception(
                        f"Error getting vertex ui config: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error getting vertex ui config: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error fetching ui config: {str(e)}")
            return {"Error fetching ui config": str(e)}

    def parse_schedule(self, cron):
        return get_description(cron)

    async def list_schedules(self, region_id, page_size=100, next_page_token=None):
        try:
            self._validate_region_id(region_id)
            result = {}

            if next_page_token:
                api_endpoint = f"https://{region_id}-aiplatform.googleapis.com/v1/projects/{self.project_id}/locations/{region_id}/schedules?orderBy=createTime desc&pageToken={next_page_token}&pageSize={page_size}&filter=createNotebookExecutionJobRequest:*"

            else:
                api_endpoint = f"https://{region_id}-aiplatform.googleapis.com/v1/projects/{self.project_id}/locations/{region_id}/schedules?orderBy=createTime desc&pageSize={page_size}&filter=createNotebookExecutionJobRequest:*"

            headers = self.create_headers()
            async with self.client_session.get(
                api_endpoint, headers=headers
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    resp = await response.json()
                    if not resp:
                        return result
                    else:
                        schedule_list = []
                        schedules = resp.get("schedules")
                       
                        for schedule in schedules:
                            # filter for a workbench schedule
                            # using the custom label added while creating the schedule on plugin
                            if not (request := schedule.get("createNotebookExecutionJobRequest")):
                                continue
                            if not (job := request.get("notebookExecutionJob")):
                                continue
                            if not (labels := job.get("labels")):
                                continue
                            custom_label_value = labels.get(
                                "aiplatform.googleapis.com/colab_enterprise_entry_service"
                            )
                            if custom_label_value != "workbench":
                                 continue    
                            
                            # parsing to get the required schedule value
                            max_run_count = schedule.get("maxRunCount")
                            cron = schedule.get("cron")
                            cron_value = (
                                cron.split(" ", 1)[1]
                                if (cron and "TZ" in cron)
                                else cron
                            )
                            if max_run_count == "1" and cron_value == "* * * * *":
                                schedule_value = "run once"
                            else:
                                schedule_value = self.parse_schedule(cron_value)

                            formatted_schedule = {
                                "name": schedule.get("name"),
                                "displayName": schedule.get("displayName"),
                                "schedule": schedule_value,
                                "status": schedule.get("state"),
                                "createTime": schedule.get("createTime"),
                                "nextRunTime": schedule.get("nextRunTime"),
                                "lastScheduledRunResponse": schedule.get(
                                    "lastScheduledRunResponse"
                                ),
                            }
                            schedule_list.append(formatted_schedule)
                        resp["schedules"] = schedule_list
                        result.update(resp)
                        return result
                elif response.status == HTTP_STATUS_FORBIDDEN:
                    resp = await response.json()
                    return resp
                else:
                    self.log.exception(
                        f"Error listing schedules: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error listing schedules: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error fetching schedules: {str(e)}")
            return {"Error fetching schedules": str(e)}

    async def pause_schedule(self, region_id, schedule_id):
        try:
            self._validate_region_id(region_id)
            api_endpoint = (
                f"https://{region_id}-aiplatform.googleapis.com/v1/{schedule_id}:pause"
            )

            headers = self.create_headers()
            async with self.client_session.post(
                api_endpoint, headers=headers
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    return await response.json()
                elif response.status == HTTP_STATUS_NO_CONTENT:
                    return {"message": "Schedule paused successfully"}
                else:
                    self.log.exception(
                        f"Error pausing the schedule: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error pausing the schedule: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error pausing schedule: {str(e)}")
            return {"Error pausing schedule": str(e)}

    async def resume_schedule(self, region_id, schedule_id):
        try:
            self._validate_region_id(region_id)
            api_endpoint = (
                f"https://{region_id}-aiplatform.googleapis.com/v1/{schedule_id}:resume"
            )

            headers = self.create_headers()
            async with self.client_session.post(
                api_endpoint, headers=headers
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    return await response.json()
                elif response.status == HTTP_STATUS_NO_CONTENT:
                    return {"message": "Schedule resumed successfully"}
                else:
                    self.log.exception(
                        f"Error resuming the schedule: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error resuming the schedule: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error resuming schedule: {str(e)}")
            return {"Error resuming schedule": str(e)}

    async def delete_schedule(self, region_id, schedule_id):
        try:
            self._validate_region_id(region_id)
            api_endpoint = (
                f"https://{region_id}-aiplatform.googleapis.com/v1/{schedule_id}"
            )

            headers = self.create_headers()
            async with self.client_session.delete(
                api_endpoint, headers=headers
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    return await response.json()
                elif response.status == HTTP_STATUS_NO_CONTENT:
                    return {"message": "Schedule deleted successfully"}
                else:
                    self.log.exception(
                        f"Error deleting the schedule: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error deleting the schedule: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error deleting schedule: {str(e)}")
            return {"Error deleting schedule": str(e)}

    async def get_schedule(self, region_id, schedule_id):
        try:
            self._validate_region_id(region_id)
            api_endpoint = (
                f"https://{region_id}-aiplatform.googleapis.com/v1/{schedule_id}"
            )

            headers = self.create_headers()
            async with self.client_session.get(
                api_endpoint, headers=headers
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    return await response.json()
                else:
                    self.log.exception(
                        f"Error getting the schedule: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error getting the schedule: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error getting schedule: {str(e)}")
            return {"Error getting schedule": str(e)}

    async def trigger_schedule(self, region_id, schedule_id):
        try:
            self._validate_region_id(region_id)
            data = await self.get_schedule(region_id, schedule_id)
            api_endpoint = f"https://{region_id}-aiplatform.googleapis.com/v1/projects/{self.project_id}/locations/{region_id}/notebookExecutionJobs"

            headers = self.create_headers()

            payload = data.get("createNotebookExecutionJobRequest", {}).get(
                "notebookExecutionJob", {}
            )

            payload["scheduleResourceName"] = data.get("name")
            async with self.client_session.post(
                api_endpoint, headers=headers, json=payload
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    return await response.json()
                else:
                    self.log.exception(
                        f"Error triggering the schedule: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error triggering the schedule: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error triggering schedule: {str(e)}")
            return {"Error triggering schedule": str(e)}

    async def update_schedule(self, region_id, schedule_id, input_data):
        try:
            self._validate_region_id(region_id)
            data = DescribeUpdateVertexJob(**input_data)
            custom_environment_spec = {}
            notebook_execution_job = {
                "displayName": data.display_name,
                "gcsNotebookSource": {"uri": data.gcs_notebook_source},
                "customEnvironmentSpec": custom_environment_spec,
                "labels": {
                    "aiplatform.googleapis.com/colab_enterprise_entry_service": "workbench",
                },
                "workbenchRuntime": self._build_workbench_runtime(data),
            }
            schedule_value = (
                "* * * * *" if data.schedule_value == "" else data.schedule_value
            )
            cron = (
                schedule_value
                if data.time_zone == "UTC"
                else f"TZ={data.time_zone} {schedule_value}"
            )
            # getting list of strings from UI, the api accepts dictionary, so converting it
            parameters = {
                param.split(":")[0]: param.split(":")[1] for param in data.parameters
            }

            # EUC only activates when the job carries a kernel name, so losing
            # it here would silently downgrade the schedule to the service
            # agent. The update mask replaces the whole notebook execution job,
            # so an absent key and an explicit null clear it alike; the create
            # form already blocks saving without a kernel.
            if data.kernel_name:
                notebook_execution_job["kernelName"] = data.kernel_name
            if data.kms_key_name:
                notebook_execution_job["encryptionSpec"] = {
                    "kmsKeyName": data.kms_key_name
                }
            self._apply_execution_identity(notebook_execution_job, data)
            if data.cloud_storage_bucket:
                notebook_execution_job["gcsOutputUri"] = data.cloud_storage_bucket
            if data.parameters:
                notebook_execution_job["parameters"] = parameters
            if data.machine_type:
                custom_environment_spec["machineSpec"] = {
                    "machineType": data.machine_type.split(" ", 1)[0],
                    "acceleratorType": data.accelerator_type,
                    "acceleratorCount": data.accelerator_count,
                }
            if data.network or data.subnetwork:
                custom_environment_spec["networkSpec"] = {
                    "network": data.network,
                    "subnetwork": data.subnetwork,
                    "enableInternetAccess": "TRUE" if data.enable_public_ip else "FALSE",
                }
            if data.disk_size or data.disk_type:
                custom_environment_spec["persistentDiskSpec"] = {
                    "diskSizeGb": data.disk_size,
                    "diskType": data.disk_type.split(" ", 1)[0],
                }
            shielded_instance_config = self._build_shielded_instance_config(data)
            if shielded_instance_config:
                custom_environment_spec["shieldedInstanceConfig"] = (
                    shielded_instance_config
                )

            payload = {
                "displayName": data.display_name,
                "maxConcurrentRunCount": "1",
                "cron": cron,
                "createNotebookExecutionJobRequest": {
                    "parent": f"projects/{self.project_id}/locations/{region_id}",
                    "notebookExecutionJob": notebook_execution_job,
                },
            }

            if data.start_time:
                payload["startTime"] = data.start_time
            if data.end_time:
                payload["endTime"] = data.end_time

            if data.max_run_count:
                payload["maxRunCount"] = data.max_run_count

            keys = payload.keys()
            keys_to_filter = ["displayName", "maxConcurrentRunCount"]
            filtered_keys = [
                item for item in keys if not any(key in item for key in keys_to_filter)
            ]
            update_mask = ",".join(filtered_keys)
            api_endpoint = f"https://{region_id}-aiplatform.googleapis.com/v1/{schedule_id}?updateMask={update_mask}"

            headers = self.create_headers()
            async with self.client_session.patch(
                api_endpoint, headers=headers, json=payload
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    return await response.json()
                else:
                    self.log.exception(
                        f"Error updating the schedule: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error updating the schedule: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(f"Error updating schedule: {str(e)}")
            return {"error": str(e)}

    async def list_notebook_execution_jobs(
        self, region_id, schedule_id, order_by, page_size=None, start_date=None
    ):
        try:
            self._validate_region_id(region_id)
            execution_jobs = []
            if page_size:
                api_endpoint = f"https://{region_id}-aiplatform.googleapis.com/v1/projects/{self.project_id}/locations/{region_id}/notebookExecutionJobs?filter=schedule={schedule_id}&pageSize={page_size}&orderBy={order_by}"
            else:
                api_endpoint = f"https://{region_id}-aiplatform.googleapis.com/v1/projects/{self.project_id}/locations/{region_id}/notebookExecutionJobs?filter=schedule={schedule_id}&orderBy={order_by}"

            headers = self.create_headers()
            async with self.client_session.get(
                api_endpoint, headers=headers
            ) as response:
                if response.status == HTTP_STATUS_OK:
                    resp = await response.json()
                    if not resp:
                        return execution_jobs
                    else:
                        jobs = resp.get("notebookExecutionJobs")
                        for job in jobs:
                            if start_date:
                                # 1. Get the date part (YYYY-MM-DD)
                                start_date_only = start_date.partition("T")[0]
                                job_create_date = job.get("createTime", "").partition("T")[0]

                                # 2. Extract YYYY-MM by splitting on the hyphen and joining the first two elements.
                                #    Example: '2025-10-13' -> ['2025', '10', '13'] -> '2025-10'
                                start_year_month = "-".join(start_date_only.split("-")[:2])
                                job_year_month = "-".join(job_create_date.split("-")[:2])

                                if start_year_month == job_year_month:
                                    execution_jobs.append(job)
                            else:
                                execution_jobs.append(job)
                        return execution_jobs
                else:
                    self.log.exception(
                        f"Error fetching notebook execution jobs: {response.reason} {await response.text()}"
                    )
                    raise Exception(
                        f"Error fetching notebook execution jobs: {response.reason} {await response.text()}"
                    )
        except Exception as e:
            self.log.exception(
                f"Error fetching list of notebook execution jobs: {str(e)}"
            )
            return {"Error fetching list of notebook execution jobs": str(e)}
