/**
 * @license
 * Copyright 2026 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

// Vertex.tsx pulls in JupyterLab UI modules that Jest can't load (ESM);
// replace them, and the HTTP handler, before importing it.
jest.mock('@jupyterlab/apputils', () => ({
  Notification: { error: jest.fn(), success: jest.fn() }
}));
jest.mock('react-toastify', () => ({
  toast: { error: jest.fn(), success: jest.fn() }
}));
jest.mock('../handler/Handler', () => ({ requestAPI: jest.fn() }));
jest.mock('../services/LoggingService', () => ({
  SchedulerLoggingService: { log: jest.fn() },
  LOG_LEVEL: { ERROR: 'error', INFO: 'info' }
}));
jest.mock('../utils/ErrorUtils', () => ({
  handleErrorToast: jest.fn(),
  handleEucConsentToast: jest.fn()
}));
jest.mock('../scheduler/common/ExpandToastMessage', () => () => null);
jest.mock('../utils/Config', () => ({
  toastifyCustomStyle: {},
  toastifyCustomWidth: {}
}));
jest.mock('../services/ConfigService', () => ({ ConfigService: {} }));
// Const.ts reads package.json with require(), which ts-jest rejects.
jest.mock('../utils/Const', () => ({
  ABORT_MESSAGE: 'signal is aborted without reason',
  API_HEADER_BEARER: 'Bearer ',
  API_HEADER_CONTENT_TYPE: 'application/json',
  DEFAULT_TIME_ZONE: 'UTC',
  HTTP_STATUS_FORBIDDEN: 403,
  scheduleMode: 'runNow'
}));

import { requestAPI } from '../handler/Handler';
import { VertexServices } from '../services/Vertex';
import { iamPermissionDenied } from './serviceDisabledFixtures';

const mockRequestAPI = requestAPI as jest.Mock;

/** Records the banner state as NotebookScheduler would hold it. */
function bannerState() {
  const state = {
    isApiError: false,
    apiError: '',
    apiEnableUrl: [] as string[]
  };
  return {
    state,
    setIsApiError: (v: boolean) => (state.isApiError = v),
    setApiError: (v: string) => (state.apiError = v),
    setApiEnableUrl: (v: string[]) => (state.apiEnableUrl = v)
  };
}

/** Calls machineTypeAPIService and waits until it has handled the response. */
async function loadMachineTypes(
  banner: ReturnType<typeof bannerState>,
  setMachineTypeList: jest.Mock
): Promise<void> {
  await new Promise<void>(resolve => {
    VertexServices.machineTypeAPIService(
      'us-central1',
      setMachineTypeList,
      (loading: boolean) => {
        if (!loading) {
          resolve();
        }
      },
      banner.setIsApiError,
      banner.setApiError,
      banner.setApiEnableUrl
    );
  });
}

describe('VertexServices.machineTypeAPIService', () => {
  beforeEach(() => mockRequestAPI.mockReset());

  it('shows the banner for a 403 from uiConfig', async () => {
    mockRequestAPI.mockResolvedValueOnce({ error: iamPermissionDenied() });
    const banner = bannerState();
    await loadMachineTypes(banner, jest.fn());
    expect(banner.state.isApiError).toBe(true);
    expect(banner.state.apiError).toMatch(/^Permission 'aiplatform/);
  });

  it('clears the 403 banner when the next uiConfig call succeeds', async () => {
    const machineTypes = [
      { machineType: 'n1-standard-2', acceleratorConfigs: [] }
    ];
    mockRequestAPI
      .mockResolvedValueOnce({ error: iamPermissionDenied() })
      .mockResolvedValueOnce(machineTypes);
    const banner = bannerState();
    const setMachineTypeList = jest.fn();

    await loadMachineTypes(banner, setMachineTypeList);
    expect(banner.state.isApiError).toBe(true);

    await loadMachineTypes(banner, setMachineTypeList);
    expect(setMachineTypeList).toHaveBeenLastCalledWith(machineTypes);
    expect(banner.state).toEqual({
      isApiError: false,
      apiError: '',
      apiEnableUrl: []
    });
  });
});
