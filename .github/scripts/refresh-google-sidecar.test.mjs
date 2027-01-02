import { test } from 'node:test';
import assert from 'node:assert/strict';
import { refreshSidecar } from './refresh-google-sidecar.mjs';

function fixture(project = 'absolute-test-project') {
  const prefix = `us-central1-docker.pkg.dev/${project}/`;
  const image = (char) =>
    prefix + 'cloud-run-source-deploy/pf-mcp@sha256:' + char.repeat(64);
  const ready = [{ type: 'Ready', status: 'True' }];
  const status = (name) => ({
    conditions: structuredClone(ready),
    latestCreatedRevisionName: name,
    latestReadyRevisionName: name,
    traffic: [{ revisionName: name, percent: 100 }]
  });
  const publicService = { status: status('pf-mcp-00042-abc') };
  const ingress = {
    name: 'pf-mcp-1',
    image: image('f'),
    ports: [{ containerPort: 8080 }]
  };
  const publicRevision = {
    spec: {
      containers: [
        {
          name: 'nango-private',
          image: prefix + 'other@sha256:' + 'e'.repeat(64)
        },
        ingress
      ]
    },
    status: {
      conditions: ready,
      containerStatuses: [{ name: 'pf-mcp-1', imageDigest: image('f') }]
    }
  };
  const sidecar = {
    name: 'pfmcp',
    image: image('c'),
    command: ['python'],
    args: ['-m', 'src.servers.google_worker'],
    env: [{ name: 'GCS_READ_OBJECT_ENABLED', value: 'false' }],
    resources: { limits: { cpu: '1', memory: '1Gi' } }
  };
  const worker = {
    name: 'worker',
    image: prefix + 'workflow-api/google-worker@sha256:' + 'a'.repeat(64),
    env: [
      {
        name: 'EXISTING_SECRET',
        valueFrom: { secretKeyRef: { name: 'job-secret', key: '3' } }
      }
    ]
  };
  const service = {
    metadata: {
      resourceVersion: '1',
      annotations: { 'run.googleapis.com/ingress': 'internal' }
    },
    spec: {
      template: {
        spec: {
          serviceAccountName: `workflo-google-${project === 'workflo-prod' ? 'prod' : 'stage'}@${project}.iam.gserviceaccount.com`,
          containers: [worker, sidecar],
          timeoutSeconds: 60
        }
      }
    },
    status: status('workflo-google-worker-00021-abc')
  };
  const logs = [],
    calls = [];
  const run = (args) => {
    calls.push(args);
    assert.ok(args.includes('--project=' + project));
    assert.ok(args.includes('--region=us-central1'));
    if (args[2] === 'describe')
      return JSON.stringify(
        args[3] === 'pf-mcp'
          ? publicService
          : args[3] === 'workflo-google-worker'
            ? service
            : publicRevision
      );
    assert.deepEqual(args, [
      'run',
      'services',
      'update',
      'workflo-google-worker',
      '--project=' + project,
      '--region=us-central1',
      '--quiet',
      '--container=pfmcp',
      '--image=' + ingress.image
    ]);
    sidecar.image = ingress.image;
    service.metadata.resourceVersion = String(
      Number(service.metadata.resourceVersion) + 1
    );
    return '';
  };
  return {
    project,
    image,
    publicService,
    publicRevision,
    ingress,
    sidecar,
    worker,
    service,
    logs,
    calls,
    run,
    log: (line) => logs.push(line)
  };
}

for (const project of ['absolute-test-project', 'workflo-prod']) {
  test(
    'pins only the sidecar to the healthy public digest in ' + project,
    () => {
      const f = fixture(project),
        before = structuredClone(f.service.spec.template.spec);
      assert.equal(refreshSidecar(project, f.run, f.log), 'updated');
      before.containers.find((c) => c.name === 'pfmcp').image = f.image('f');
      assert.deepEqual(f.service.spec.template.spec, before);
      assert.ok(
        f.logs.some(
          (line) =>
            line.includes('old=' + f.image('c')) &&
            line.includes('new=' + f.image('f'))
        )
      );
      assert.equal(refreshSidecar(project, f.run, f.log), 'unchanged');
      assert.equal(f.calls.filter((a) => a[2] === 'update').length, 1);
    }
  );
}

test('unhealthy, unresolved and foreign images keep the sidecar and warn without a write', () => {
  for (const mutate of [
    (f) => (f.publicService.status.conditions[0].status = 'False'),
    (f) =>
      (f.publicService.status.latestCreatedRevisionName = 'pf-mcp-pending'),
    (f) => (f.publicService.status.traffic[0].percent = 50),
    (f) =>
      f.publicService.status.traffic.push({
        revisionName: 'pf-mcp-old',
        percent: 0
      }),
    (f) => (f.publicRevision.status.conditions[0].status = 'False'),
    (f) => delete f.publicRevision.status.containerStatuses,
    (f) => (f.ingress.ports = undefined),
    (f) =>
      (f.publicRevision.spec.containers[0].ports = [{ containerPort: 9000 }]),
    (f) =>
      (f.publicRevision.status.containerStatuses[0].name = 'nango-private'),
    (f) =>
      (f.publicRevision.status.containerStatuses[0].imageDigest = f.image('e')),
    (f) => {
      f.ingress.image = 'pf-mcp:latest';
      f.publicRevision.status.containerStatuses[0].imageDigest =
        f.ingress.image;
    },
    (f) => {
      f.ingress.image = f
        .image('f')
        .replace('absolute-test-project', 'workflo-prod');
      f.publicRevision.status.containerStatuses[0].imageDigest =
        f.ingress.image;
    },
    (f) => (f.worker.image = 'google-worker:latest'),
    (f) =>
      (f.service.status.latestCreatedRevisionName =
        'workflo-google-worker-pending')
  ]) {
    const f = fixture();
    mutate(f);
    const before = structuredClone(f.sidecar);
    assert.equal(refreshSidecar(f.project, f.run, f.log), 'skipped');
    assert.deepEqual(f.sidecar, before);
    assert.equal(f.calls.filter((a) => a[2] === 'update').length, 0);
    assert.ok(f.logs.some((line) => line.includes('::warning::')));
  }
  const f = fixture();
  assert.equal(
    refreshSidecar(
      f.project,
      () => {
        throw Error('Access denied');
      },
      f.log
    ),
    'skipped'
  );
  assert.ok(f.logs.some((line) => line.includes('permissions')));
});

test('a failed update is visible and does not trigger unrelated writes or rollback', () => {
  const f = fixture();
  assert.throws(
    () =>
      refreshSidecar(
        f.project,
        (args) => {
          if (args[2] === 'update') throw Error('Update failed');
          return f.run(args);
        },
        f.log
      ),
    /Update failed/
  );
  assert.equal(f.sidecar.image, f.image('c'));
});

test('verifies that the Node image, env and GCS flag were not changed', () => {
  for (const change of [
    (f) =>
      (f.worker.image = f.worker.image.replace('a'.repeat(64), 'b'.repeat(64))),
    (f) => (f.sidecar.env[0].value = 'true')
  ]) {
    const f = fixture();
    assert.throws(
      () =>
        refreshSidecar(
          f.project,
          (args) => {
            const result = f.run(args);
            if (args[2] === 'update') change(f);
            return result;
          },
          f.log
        ),
      /verification failed/
    );
  }
});

test('reconciles again if the public digest changes during the update', () => {
  const f = fixture();
  let updates = 0;
  assert.equal(
    refreshSidecar(
      f.project,
      (args) => {
        const result = f.run(args);
        if (args[2] === 'update' && updates++ === 0) {
          f.ingress.image = f.image('e');
          f.publicRevision.status.containerStatuses[0].imageDigest =
            f.image('e');
        }
        return result;
      },
      f.log
    ),
    'updated'
  );
  assert.equal(f.sidecar.image, f.image('e'));
  assert.equal(updates, 2);
});

test('unknown environments fail before cloud access', () => {
  assert.throws(
    () => refreshSidecar('other', () => assert.fail('cloud access')),
    /Unknown/
  );
});

test('retries an observed concurrent private update before writing', () => {
  const f = fixture();
  let reads = 0;
  const state = refreshSidecar(
    f.project,
    (args) => {
      if (
        args[2] === 'describe' &&
        args[3] === 'workflo-google-worker' &&
        ++reads === 2
      )
        f.service.metadata.resourceVersion = '2';
      return f.run(args);
    },
    f.log
  );
  assert.equal(state, 'updated');
  assert.equal(f.calls.filter((a) => a[2] === 'update').length, 1);
});

test('persistent contention warns after three attempts and never writes', () => {
  const f = fixture();
  let reads = 0;
  assert.equal(
    refreshSidecar(
      f.project,
      (args) => {
        if (args[2] === 'describe' && args[3] === 'workflo-google-worker')
          f.service.metadata.resourceVersion = String(++reads);
        return f.run(args);
      },
      f.log
    ),
    'skipped'
  );
  assert.equal(reads, 6);
  assert.equal(f.calls.filter((a) => a[2] === 'update').length, 0);
  assert.ok(f.logs.some((line) => line.includes('three attempts')));
  assert.equal(f.sidecar.image, f.image('c'));
});

test('warnings identify failed reads without echoing private command output', () => {
  const f = fixture();
  refreshSidecar(
    f.project,
    () => {
      throw Error('PRIVATE_CREDENTIAL_VALUE');
    },
    f.log
  );
  assert.ok(
    f.logs.some((line) => line.includes('services/workflo-google-worker'))
  );
  assert.ok(f.logs.every((line) => !line.includes('PRIVATE_CREDENTIAL_VALUE')));
});

test('a sidecar-only refresh repairs a legacy floating tag using the verified public digest', () => {
  const f = fixture();
  f.sidecar.image = 'legacy.example/pf-mcp:latest';
  const before = structuredClone(f.worker);
  assert.equal(refreshSidecar(f.project, f.run, f.log), 'updated');
  assert.equal(f.sidecar.image, f.image('f'));
  assert.deepEqual(f.worker, before);
});
