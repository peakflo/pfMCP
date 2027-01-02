import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

for (const [environment, project] of [
  ["stage", "absolute-test-project"],
  ["production", "workflo-prod"],
]) {
  test(
    environment +
      " refreshes only after its public deployment, with the same environment and validate-only guard",
    () => {
      const workflow = readFileSync(
        new URL("../workflows/" + environment + ".yml", import.meta.url),
        "utf8",
      );
      const hook = workflow.split("      - name: Refresh private Google sidecar image\n")[1];
      assert.ok(hook);
      assert.ok(
        workflow.indexOf("- name: Deploy to GCP") <
          workflow.indexOf("- name: Refresh private Google sidecar image"),
      );
      assert.ok(hook.includes("run: node .github/scripts/refresh-google-sidecar.mjs " + project));
      if (environment === "production")
        assert.ok(
          hook.includes("if: github.event_name != 'workflow_dispatch' || !inputs.validate_only"),
        );
      assert.doesNotMatch(hook, /continue-on-error|update-env|set-env|secrets|iam-policy/);
    },
  );
}
