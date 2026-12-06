// Railway Infrastructure as Code for the app services (replaces the
// deprecated railway*.toml config files). Railway does NOT read this file
// on deploy — changes reach Railway only via `railway config plan` then
// `railway config apply`, run from this directory or the repo root.
// Handbook: operations/railway.md.
//
// A named partial: this file owns only what it declares. Postgres, Redis and
// their volumes are deliberately left out, so an apply can never touch them.
// Removing a service or `webVolume` below DELETES it on the next apply.
import { defineRailway, github, project, service, volume } from "railway/iac";

export const partial = "dogboxx-app";

export default defineRailway(() => {
  const repo = github("MarcusGrazette/dogboxx-booking-app", { branch: "main", checkSuites: false });
  const region = "europe-west4-drams3a";
  // Nixpacks, as under the old railway*.toml files — scripts and runbooks rely
  // on its /opt/venv layout (e.g. `railway ssh … /opt/venv/bin/flask`).
  const build = { builder: "NIXPACKS" as const };

  // Photo uploads, mounted on web only. Destructive if removed or shrunk.
  const webVolume = volume("web-volume", {
    alerts: { usage: { "100": {}, "80": {}, "95": {} } },
    allowOnlineResize: true,
    region,
    sizeMB: 5000,
  });

  const web = service("web", {
    source: repo,
    build,
    // Volume symlink → migrations → gunicorn (gevent worker) — see the script.
    start: "bash scripts/start.sh",
    healthcheck: "/health",
    healthcheckTimeout: 60,
    // Restart policy is ON_FAILURE, Railway's default — it stores the default
    // as null, so declaring it here would show as a change on every plan.
    deploy: { restartPolicyMaxRetries: 3 },
    replicas: { [region]: 1 },
    domains: ["app.dogboxx.org"],
    volumeMounts: { "/data/uploads": webVolume },
  });

  // One-shot Flask CLI jobs: no healthcheck (they never open a port), never
  // restarted. Schedules are UTC.
  const cron = (name: string, start: string, cronSchedule: string, extra = {}) =>
    service(name, {
      source: repo,
      build,
      start,
      replicas: { [region]: 1 },
      deploy: { cronSchedule, restartPolicyType: "NEVER" },
      ...extra,
    });

  const sessionCleanup = cron(
    "session-cleanup",
    "flask session_cleanup && flask sweep-push-subscriptions",
    "0 4 * * *",
  );
  const reconcileUploads = cron(
    "reconcile-uploads",
    "flask reconcile-uploads",
    "0 3 * * 1",
    { networking: { privateNetworkEndpoint: "reconcile-web-data-uploads" } },
  );
  // 09/10 UTC cover 10:00 London in BST/GMT; the command checks the London
  // clock and only the matching run sends.
  const walkerSummaries = cron(
    "walker-summaries",
    "flask send-walker-summaries",
    "0 9,10 * * 1-5",
  );

  // Nightly pg_dump → R2 over the private network (FEATURES #101). Its own
  // image (backup/Dockerfile, FROM postgres:18) so pg_dump matches the server;
  // the image's CMD runs backup/backup.sh. Variables (set in the dashboard):
  // DATABASE_URL=${{Postgres.DATABASE_URL}}, R2_ACCESS_KEY_ID,
  // R2_SECRET_ACCESS_KEY, R2_ENDPOINT_URL, optional SENTRY_DSN=${{web.SENTRY_DSN}}
  // (the script defines the Sentry Cron monitor; keep its schedule in step).
  const dbBackup = service("db-backup", {
    source: repo,
    build: { builder: "DOCKERFILE" as const, dockerfilePath: "backup/Dockerfile" },
    replicas: { [region]: 1 },
    deploy: { cronSchedule: "0 2 * * *", restartPolicyType: "NEVER" },
  });

  return project("disciplined-creation", {
    variables: { managed: false },
    resources: [web, webVolume, sessionCleanup, reconcileUploads, walkerSummaries, dbBackup],
  });
});
