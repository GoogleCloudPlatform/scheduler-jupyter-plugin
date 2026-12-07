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

import {
  ConsoleLinkResolver,
  ENABLE_API_DOC_URL,
  IConsoleOriginSource
} from '../utils/ConsoleLinks';
import {
  DefaultKind,
  ErrorKindRegistry,
  IErrorInfo,
  IErrorKind,
  IReasonErrorKind,
  ServiceDisabledKind,
  findErrorInfo
} from '../utils/ApiErrorKinds';
import {
  composerDisabled,
  iamPermissionDenied,
  translationDisabled
} from './serviceDisabledFixtures';

const GLOBAL = 'https://console.cloud.google.com';
const EU = 'https://console.eu.cloud.google.com';

/** `managed` defaults to true: a Workbench image with the marker. */
function resolverFor(
  origin: string | null,
  managed = true
): ConsoleLinkResolver {
  const source: IConsoleOriginSource = {
    getOrigin: () => origin,
    isManaged: () => managed
  };
  return new ConsoleLinkResolver(source);
}

/** The SERVICE_DISABLED ErrorInfo of a fixture. */
function infoOf(error: { details: unknown[] }): IErrorInfo {
  return error.details[0] as IErrorInfo;
}

describe('findErrorInfo', () => {
  it('returns the ErrorInfo entry, skipping other detail types', () => {
    expect(findErrorInfo(translationDisabled())?.reason).toBe(
      'SERVICE_DISABLED'
    );
  });

  it.each([undefined, null, {}, { details: 'x' }, { details: [{}] }])(
    'returns null for %j',
    error => {
      expect(findErrorInfo(error as any)).toBeNull();
    }
  );
});

describe('ServiceDisabledKind', () => {
  it('links the global Console API page (project ID)', () => {
    const kind = new ServiceDisabledKind(resolverFor(GLOBAL));
    const error = composerDisabled();
    expect(kind.toBanner(error, infoOf(error))).toEqual({
      message: 'Cloud Composer API is disabled in project durczokj-1-237346.',
      url: `${GLOBAL}/apis/api/composer.googleapis.com/overview?project=durczokj-1-237346`
    });
  });

  it('reads a project number', () => {
    const kind = new ServiceDisabledKind(resolverFor(GLOBAL));
    const error = translationDisabled();
    expect(kind.toBanner(error, infoOf(error)).message).toBe(
      'Cloud Translation API is disabled in project 1007353032215.'
    );
  });

  it('links the global Console API page outside Workbench', () => {
    const kind = new ServiceDisabledKind(resolverFor(null, false));
    const error = composerDisabled();
    expect(kind.toBanner(error, infoOf(error)).url).toBe(
      `${GLOBAL}/apis/api/composer.googleapis.com/overview?project=durczokj-1-237346`
    );
  });

  it('links the docs on a Workbench image without an origin', () => {
    const kind = new ServiceDisabledKind(resolverFor(null, true));
    const error = composerDisabled();
    expect(kind.toBanner(error, infoOf(error)).url).toBe(ENABLE_API_DOC_URL);
  });

  it('links the docs on a Jurisdictional Console', () => {
    const kind = new ServiceDisabledKind(resolverFor(EU));
    const error = composerDisabled();
    expect(kind.toBanner(error, infoOf(error)).url).toBe(ENABLE_API_DOC_URL);
  });

  it('never links the URL from the error message', () => {
    for (const origin of [GLOBAL, EU, null]) {
      const kind = new ServiceDisabledKind(resolverFor(origin));
      const error = translationDisabled();
      const banner = kind.toBanner(error, infoOf(error));
      expect(banner.url).not.toContain('console.developers');
      expect(banner.message).not.toContain('https://');
    }
  });

  it.each(['projects/', 'projects/My-Project', 'projects/a/b', 'folders/123'])(
    'links the docs and drops the project for consumer %j',
    consumer => {
      const kind = new ServiceDisabledKind(resolverFor(GLOBAL));
      const error = composerDisabled();
      error.details[0].metadata.consumer = consumer;
      expect(kind.toBanner(error, infoOf(error))).toEqual({
        message: 'Cloud Composer API is disabled.',
        url: ENABLE_API_DOC_URL
      });
    }
  );

  it('links the docs for a service outside googleapis.com', () => {
    const kind = new ServiceDisabledKind(resolverFor(GLOBAL));
    const error = composerDisabled();
    error.details[0].metadata.service = 'evil.com/x';
    expect(kind.toBanner(error, infoOf(error)).url).toBe(ENABLE_API_DOC_URL);
  });

  it('uses a fixed message without serviceTitle', () => {
    const kind = new ServiceDisabledKind(resolverFor(GLOBAL));
    const error = composerDisabled();
    delete (error.details[0].metadata as any).serviceTitle;
    expect(kind.toBanner(error, infoOf(error)).message).toBe(
      'A required API is disabled.'
    );
  });
});

describe('DefaultKind', () => {
  it('shows the first sentence without the global Console URL', () => {
    expect(new DefaultKind().toBanner(iamPermissionDenied(), null)).toEqual({
      message:
        "Permission 'aiplatform.schedules.list' denied on resource '//aiplatform.googleapis.com/projects/durczokj-1-237346/locations/us-central1' (or it may not exist).",
      url: null
    });
  });

  it('adds the final period when missing', () => {
    expect(new DefaultKind().toBanner({ message: 'Forbidden' }, null)).toEqual({
      message: 'Forbidden.',
      url: null
    });
  });

  it('uses a generic text without a message', () => {
    expect(new DefaultKind().toBanner({ code: 403 }, null)).toEqual({
      message: 'Permission denied.',
      url: null
    });
  });
});

describe('ErrorKindRegistry', () => {
  const fakeKind: IReasonErrorKind = {
    reason: 'SERVICE_DISABLED',
    toBanner: () => ({ message: 'from kind', url: 'https://example.com' })
  };
  const registry = new ErrorKindRegistry([fakeKind], new DefaultKind());

  it('passes the error and its ErrorInfo to the kind', () => {
    const spy = jest.fn(() => ({ message: 'm', url: null }));
    const kind: IReasonErrorKind = {
      reason: 'SERVICE_DISABLED',
      toBanner: spy
    };
    const error = composerDisabled();
    new ErrorKindRegistry([kind], new DefaultKind()).toBanner(error);
    expect(spy).toHaveBeenCalledWith(error, infoOf(error));
  });

  it('accepts any IErrorKind as the fallback', () => {
    const fallback: IErrorKind = {
      toBanner: () => ({ message: 'from fallback', url: null })
    };
    const withFake = new ErrorKindRegistry([fakeKind], fallback);
    expect(withFake.toBanner(iamPermissionDenied()).message).toBe(
      'from fallback'
    );
  });

  it('passes null ErrorInfo to the fallback when there is none', () => {
    const spy = jest.fn(() => ({ message: 'm', url: null }));
    new ErrorKindRegistry([], { toBanner: spy }).toBanner({ code: 403 });
    expect(spy).toHaveBeenCalledWith({ code: 403 }, null);
  });

  it('routes a registered reason to its kind', () => {
    expect(registry.toBanner(composerDisabled())).toEqual({
      message: 'from kind',
      url: 'https://example.com'
    });
  });

  it('routes an unregistered reason to the fallback, without a link', () => {
    expect(registry.toBanner(iamPermissionDenied()).url).toBeNull();
  });

  it('routes an error without ErrorInfo to the fallback', () => {
    expect(registry.toBanner({ code: 403, message: 'Forbidden' })).toEqual({
      message: 'Forbidden.',
      url: null
    });
  });

  it('rejects two kinds for the same reason', () => {
    expect(
      () => new ErrorKindRegistry([fakeKind, fakeKind], new DefaultKind())
    ).toThrow('Duplicate error kind for reason SERVICE_DISABLED');
  });
});
