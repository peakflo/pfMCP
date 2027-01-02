// Kept identical in pfMCP and workflow-builder so either release can reconcile.
import { execFileSync } from 'node:child_process';
import { isDeepStrictEqual } from 'node:util';
import { pathToFileURL } from 'node:url';

class PreflightError extends Error {}

const SERVICE = 'workflo-google-worker';
const REGION = 'us-central1';
const PROJECTS = ['absolute-test-project', 'workflo-prod'];
const ready = (resource) =>
  resource?.status?.conditions?.some(
    (condition) => condition.type === 'Ready' && condition.status === 'True'
  );
const settled = (service) => {
  const status = service?.status;
  return (
    ready(service) &&
    status.latestCreatedRevisionName === status.latestReadyRevisionName &&
    status.traffic?.length === 1 &&
    status.traffic[0].revisionName === status.latestReadyRevisionName &&
    status.traffic[0].percent === 100
  );
};

export function refreshSidecar(project, run, log = console.log) {
  if (!PROJECTS.includes(project)) throw Error('Unknown sidecar environment');
  const scope = ['--project=' + project, '--region=' + REGION];
  const read = (kind, name) => {
    let response;
    try {
      response = run([
        'run',
        kind,
        'describe',
        name,
        ...scope,
        '--format=json'
      ]);
    } catch {
      throw new PreflightError(
        `cannot read ${kind}/${name}; check deploy permissions`
      );
    }
    try {
      return JSON.parse(response);
    } catch {
      throw new PreflightError(
        `invalid Cloud Run response for ${kind}/${name}`
      );
    }
  };
  const digest = (image, repository = 'cloud-run-source-deploy/pf-mcp') => {
    const prefix = `${REGION}-docker.pkg.dev/${project}/${repository}@sha256:`;
    if (
      !image?.startsWith(prefix) ||
      !/^[a-f0-9]{64}$/.test(image.slice(prefix.length))
    )
      throw new PreflightError('Unverified image');
    return image;
  };
  const servingImage = () => {
    const service = read('services', 'pf-mcp');
    if (!settled(service))
      throw new PreflightError('Public pfMCP is not healthy and settled');
    const name = service.status.latestReadyRevisionName;
    if (!/^pf-mcp-[a-z0-9-]+$/.test(name))
      throw new PreflightError('Unexpected revision');
    const revision = read('revisions', name);
    if (!ready(revision))
      throw new PreflightError('Public revision is not ready');
    const containers = revision.spec?.containers;
    const ingress = containers?.filter((container) => container.ports?.length);
    if (ingress?.length !== 1 || !ingress[0].name)
      throw new PreflightError('Ambiguous ingress');
    const statuses = revision.status.containerStatuses;
    const image = statuses?.length
      ? statuses.filter((container) => container.name === ingress[0].name)
      : [{ imageDigest: revision.status.imageDigest }];
    if (image.length !== 1 || image[0].imageDigest !== ingress[0].image)
      throw new PreflightError('Unverified ingress image');
    return digest(image[0].imageDigest);
  };
  const inspect = () => {
    const service = read('services', SERVICE);
    const spec = service.spec?.template?.spec;
    const containers = spec?.containers;
    const sidecar = containers?.find((container) => container.name === 'pfmcp');
    const worker = containers?.find((container) => container.name === 'worker');
    const email = `workflo-google-${project === 'workflo-prod' ? 'prod' : 'stage'}@${project}.iam.gserviceaccount.com`;
    if (
      !settled(service) ||
      containers?.length !== 2 ||
      service.metadata?.annotations?.['run.googleapis.com/ingress'] !==
        'internal' ||
      service.metadata?.annotations?.[
        'run.googleapis.com/invoker-iam-disabled'
      ] === 'true' ||
      spec.serviceAccountName !== email ||
      sidecar?.ports?.length ||
      sidecar?.command?.join(' ') !== 'python' ||
      sidecar?.args?.join(' ') !== '-m src.servers.google_worker' ||
      !worker
    )
      throw new PreflightError('Private worker unavailable or unexpected');
    if (typeof sidecar.image !== 'string' || !sidecar.image)
      throw new PreflightError('Private sidecar image is missing');
    // A new revision must not re-resolve a mutable Node image behind our back.
    digest(worker.image, 'workflow-api/google-worker');
    return { service, spec, sidecar };
  };
  const warning = (reason) => {
    log(
      `::warning::pfMCP sidecar refresh skipped: ${reason}. Current sidecar retained; no fallback image selected.`
    );
    return 'skipped';
  };

  for (let attempt = 0; attempt < 3; attempt++) {
    let image, before;
    try {
      before = inspect();
      image = servingImage();
    } catch (error) {
      return warning(
        error instanceof PreflightError
          ? error.message
          : 'unexpected preflight failure; inspect the release state'
      );
    }
    log(`pfMCP sidecar ${project}: old=${before.sidecar.image} new=${image}`);
    if (before.sidecar.image === image) return 'unchanged';
    // Avoid overwriting a concurrent release observed since the snapshot.
    try {
      const current = inspect();
      if (
        !isDeepStrictEqual(current.spec, before.spec) ||
        current.service.metadata.resourceVersion !==
          before.service.metadata.resourceVersion ||
        servingImage() !== image
      )
        continue;
    } catch {
      return warning('release state changed before the image update');
    }
    // Only this named container image is changed. No env/flag/IAM/secret writes.
    run([
      'run',
      'services',
      'update',
      SERVICE,
      ...scope,
      '--quiet',
      '--container=pfmcp',
      '--image=' + image
    ]);
    const after = inspect();
    const expected = structuredClone(before.spec);
    expected.containers.find((container) => container.name === 'pfmcp').image =
      image;
    if (!isDeepStrictEqual(after.spec, expected))
      throw Error(
        'Sidecar image update verification failed; inspect the serving revision. No rollback attempted.'
      );
    log(
      `Verified ${after.service.status.latestReadyRevisionName}: pfmcp=${image}; all other container settings preserved`
    );
    try {
      if (servingImage() === image) return 'updated';
    } catch {
      return warning(
        'public pfMCP became unavailable after the verified update; retaining the last verified digest'
      );
    }
  }
  return warning(
    'concurrent releases prevented convergence after three attempts; rerun reconciliation'
  );
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  const project = process.argv[2];
  if (
    project === 'workflo-prod' &&
    process.env.GITHUB_REF !== 'refs/heads/production'
  )
    throw Error(
      'Production reconciliation requires the production release branch'
    );
  const run = (args) => {
    try {
      return execFileSync('gcloud', args, {
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'pipe']
      });
    } catch {
      // Do not echo gcloud output, which can contain private configuration.
      throw Error('Cloud Run command failed');
    }
  };
  refreshSidecar(project, run);
}
