/**
 * Home Assistant's own handler for this event stores the value, so the fixture
 * does the same to it: each hold must leave the operator's choice as it found it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { keepPageAwakeWhileHidden, releaseAbandonedHold } from "./page_suspend";

type App = HTMLElement & { hass: { suspendWhenHidden?: boolean } };
let app: App;

function mountHomeAssistant(suspendWhenHidden?: boolean): void {
  app = document.createElement("home-assistant") as App;
  app.hass = { suspendWhenHidden };
  app.addEventListener("hass-suspend-when-hidden", (event) => {
    app.hass.suspendWhenHidden = (event as CustomEvent<{ suspend: boolean }>).detail.suspend;
  });
  document.body.appendChild(app);
}

beforeEach(() => mountHomeAssistant(true));
afterEach(() => {
  // Each test is a page of its own, so a hold it left running ends with it, as on pagehide.
  window.dispatchEvent(new Event("pagehide"));
  app.remove();
  localStorage.clear();
  vi.useRealTimers();
});

describe("keeping the page awake for a running turn", () => {
  it("sets the option aside and restores it", () => {
    const release = keepPageAwakeWhileHidden();
    expect(app.hass.suspendWhenHidden).toBe(false);
    release();
    expect(app.hass.suspendWhenHidden).toBe(true);
  });

  it("keeps the hold until the last of two overlapping turns ends", () => {
    const first = keepPageAwakeWhileHidden();
    const second = keepPageAwakeWhileHidden();
    first();
    first();
    expect(app.hass.suspendWhenHidden).toBe(false);
    expect(localStorage.getItem("phoenix_mcp_suspend_hold")).not.toBeNull();
    second();
    expect(app.hass.suspendWhenHidden).toBe(true);
    expect(localStorage.getItem("phoenix_mcp_suspend_hold")).toBeNull();
  });

  it("restores it when the page goes away before the turn ends", () => {
    keepPageAwakeWhileHidden();
    window.dispatchEvent(new Event("pagehide"));
    expect(app.hass.suspendWhenHidden).toBe(true);
  });

  it("keeps a later turn's hold when a turn from before the page went away ends", () => {
    const before = keepPageAwakeWhileHidden();
    window.dispatchEvent(new Event("pagehide"));
    const after = keepPageAwakeWhileHidden();
    before();
    expect(app.hass.suspendWhenHidden).toBe(false);
    expect(localStorage.getItem("phoenix_mcp_suspend_hold")).not.toBeNull();
    after();
    expect(app.hass.suspendWhenHidden).toBe(true);
    expect(localStorage.getItem("phoenix_mcp_suspend_hold")).toBeNull();
  });

  it("treats an unset option as on, as Home Assistant does", () => {
    app.remove();
    mountHomeAssistant(undefined);
    const release = keepPageAwakeWhileHidden();
    expect(app.hass.suspendWhenHidden).toBe(false);
    release();
    expect(app.hass.suspendWhenHidden).toBe(true);
  });

  it("leaves an operator who turned the option off as they chose", () => {
    app.remove();
    mountHomeAssistant(false);
    keepPageAwakeWhileHidden()();
    expect(app.hass.suspendWhenHidden).toBe(false);
  });

  it("does nothing outside Home Assistant", () => {
    app.remove();
    expect(() => keepPageAwakeWhileHidden()()).not.toThrow();
    mountHomeAssistant(true);
  });
});

describe("a page that stopped while holding the option", () => {
  // What such a page leaves behind; the page that finds it has held nothing itself.
  const abandoned = () => {
    app.hass.suspendWhenHidden = false;
    localStorage.setItem("phoenix_mcp_suspend_hold", String(Date.now()));
  };

  it("gets it back on a later load", () => {
    vi.useFakeTimers();
    abandoned();
    vi.advanceTimersByTime(600_000);
    releaseAbandonedHold();
    expect(app.hass.suspendWhenHidden).toBe(true);
    expect(localStorage.getItem("phoenix_mcp_suspend_hold")).toBeNull();
  });

  it("gets it back after the beat runs out when the reload came straight away", () => {
    vi.useFakeTimers();
    abandoned();
    releaseAbandonedHold();
    expect(app.hass.suspendWhenHidden).toBe(false);
    vi.advanceTimersByTime(180_000);
    expect(app.hass.suspendWhenHidden).toBe(true);
  });

  it("does not take a hold from a page that is still beating", () => {
    vi.useFakeTimers();
    const release = keepPageAwakeWhileHidden();
    vi.advanceTimersByTime(600_000);
    releaseAbandonedHold();
    expect(app.hass.suspendWhenHidden).toBe(false);
    release();
    expect(app.hass.suspendWhenHidden).toBe(true);
    expect(localStorage.getItem("phoenix_mcp_suspend_hold")).toBeNull();
  });

  it("waits for it once, however often the panel is opened meanwhile", () => {
    vi.useFakeTimers();
    abandoned();
    for (let open = 0; open < 3; open += 1) releaseAbandonedHold();
    expect(vi.getTimerCount()).toBe(1);
  });

  it("does not take this page's own hold when its beat fell behind, whichever bundle asks", async () => {
    // The panel and Agent Chat are separate bundles, each with its own copy of this module.
    vi.resetModules();
    const panel = await import("./page_suspend");
    const release = keepPageAwakeWhileHidden();
    localStorage.setItem("phoenix_mcp_suspend_hold", String(Date.now() - 600_000));
    releaseAbandonedHold();
    panel.releaseAbandonedHold();
    expect(app.hass.suspendWhenHidden).toBe(false);
    release();
    expect(app.hass.suspendWhenHidden).toBe(true);
  });

  it("changes nothing with no hold on record", () => {
    app.remove();
    mountHomeAssistant(false);
    releaseAbandonedHold();
    expect(app.hass.suspendWhenHidden).toBe(false);
  });
});
