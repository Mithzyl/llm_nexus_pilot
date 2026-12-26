import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { ReasoningSettings } from "../components/composer/ReasoningSettings";
import {
  availableReasoningDisplayPolicies,
  createReasoningConfiguration,
  defaultReasoningDisplayPolicy,
  resolveReasoningDisplayPolicy,
} from "../lib/reasoning-settings";

/** Auto and a deliberate choice of the preview default must produce different requests. */
test("auto never serializes an effort, but explicitly choosing medium or off survives", () => {
  const preview = {supported_efforts: ["medium", "high"] as const, supports_disable: true,
    default_effort: "medium" as const, default_enabled: true, profile_version: "preview"};
  assert.equal(createReasoningConfiguration("auto", preview), undefined);
  assert.deepEqual(createReasoningConfiguration("medium", preview), {enabled:true, effort:"medium"});
  assert.deepEqual(createReasoningConfiguration("disabled", preview), {enabled:false});
});

/** A routed model shows an explicit reset instead of marking the preview's medium as chosen. */
test("the routed effort selector lets a user return to automatic mode", () => {
  const markup = renderToStaticMarkup(createElement(ReasoningSettings, {
    effort: "auto", allowAutomatic: true, supportedEfforts: ["medium", "high"],
    supportsDisable: false, displayPolicy: "hidden", presentationCapability: "none",
    onEffortChange: () => undefined, onDisplayPolicyChange: () => undefined,
  }));
  assert.match(markup, /<strong>自动<\/strong>/);
  assert.match(markup, /aria-selected="true"[^>]*><span>自动<\/span>/);
  assert.match(markup, /中等/);
  assert.doesNotMatch(markup, /关闭/);
});

test("creates one provider-neutral reasoning request for response and Agent modes", () => {
  assert.deepEqual(createReasoningConfiguration("xhigh"), {
    enabled: true,
    effort: "xhigh",
  });
  assert.deepEqual(createReasoningConfiguration("disabled"), { enabled: false });
});

test("matches the default display policy to the model presentation capability", () => {
  assert.equal(defaultReasoningDisplayPolicy("raw"), "provider-visible");
  assert.equal(defaultReasoningDisplayPolicy("summary"), "summary-only");
  assert.equal(defaultReasoningDisplayPolicy("hidden"), "hidden");
  assert.equal(defaultReasoningDisplayPolicy("none"), "hidden");

  assert.deepEqual(availableReasoningDisplayPolicies("raw"), [
    "hidden",
    "provider-visible",
  ]);
  assert.deepEqual(availableReasoningDisplayPolicies("summary"), [
    "hidden",
    "summary-only",
  ]);
  assert.deepEqual(availableReasoningDisplayPolicies("hidden"), []);
});

test("omits unverified controls for provider-default models in either execution mode", () => {
  assert.equal(createReasoningConfiguration("medium", {
    supported_efforts: [], supports_disable: false, default_enabled: true,
    default_effort: "medium", profile_version: "strata.provider-default.v1",
  }), undefined);
});

test("preserves an explicit display preference without exposing more detail", () => {
  assert.equal(resolveReasoningDisplayPolicy("raw", "hidden"), "hidden");
  assert.equal(
    resolveReasoningDisplayPolicy("summary", "provider-visible"),
    "summary-only",
  );
  assert.equal(resolveReasoningDisplayPolicy("raw", "summary-only"), "hidden");
  assert.equal(resolveReasoningDisplayPolicy("none", "provider-visible"), "hidden");
});

test("renders effort and presentation choices behind one Composer entry", () => {
  const markup = renderToStaticMarkup(
    createElement(ReasoningSettings, {
      effort: "medium",
      supportedEfforts: ["minimal", "medium", "xhigh"],
      supportsDisable: true,
      displayPolicy: "summary-only",
      presentationCapability: "summary",
      disabled: false,
      onEffortChange: () => undefined,
      onDisplayPolicyChange: () => undefined,
    }),
  );

  assert.match(markup, /aria-label="思考设置"/);
  assert.match(markup, /中等/);
  assert.match(markup, /推理展示/);
  assert.match(markup, /显示摘要/);
  assert.doesNotMatch(markup, /显示推理/);
  assert.match(markup, /关闭/);
});
