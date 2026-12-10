/**
 * Pro restores configuration file versions, so Changes offers Restore on them
 * where the Marketplace edition shows them as history only.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { api } from "../api";
import { EDITION_RESTORABLE_TYPES } from "../edition/active";
import type { VersionSummary } from "../types";
import { comparisonWindow, listWindow, renderChanges } from "../__tests__/changes_harness";

vi.mock("../api", () => ({
  api: {
    listVersions: vi.fn(),
    getVersion: vi.fn(),
    restoreVersion: vi.fn(),
    listAccessKeys: vi.fn().mockResolvedValue([]),
    listArchivedAccessKeys: vi.fn().mockResolvedValue([]),
  },
}));

const TYPES: { type: VersionSummary["resource_type"]; id: string }[] = [
  { type: "file", id: "www/card.js" },
  { type: "yaml_config", id: "packages/lights.yaml" },
  { type: "esphome_yaml", id: "rf-blaster-2.yaml" },
];

function version(type: VersionSummary["resource_type"], id: string): VersionSummary {
  return {
    id: "v1", resource_type: type, resource_id: id, alias: id, action: "edit",
    access_key_id: "t1", access_key_name: "my_access_key", approved_by_user_id: null,
    timestamp: "2026-01-01T00:00:00Z", has_before: true, has_after: true,
  };
}

async function open(type: VersionSummary["resource_type"], id: string, before: string | null) {
  const summary = version(type, id);
  vi.mocked(api.listVersions).mockResolvedValue({ resource_type: null, resource_id: null, versions: [summary], total: 1 });
  vi.mocked(api.getVersion).mockResolvedValue({ ...summary, request_id: "r1", before: { content: before }, after: { content: "after: true\n" } } as never);
  const view = renderChanges();
  fireEvent.click(await within(listWindow()).findByText(id));
  await waitFor(() => expect(api.getVersion).toHaveBeenCalledWith("v1"));
  await waitFor(() => expect(comparisonWindow().querySelector(".change-comparison")).toBeTruthy());
  return view;
}

function openRestore(): HTMLElement[] {
  fireEvent.click(within(comparisonWindow()).getByRole("button", { name: "Restore" }));
  return screen.getAllByRole("menuitem");
}

describe("Restore of configuration file versions in Pro", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    // jsdom does not implement matchMedia, and Comparison reads it to pick its default layout.
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: () => {}, removeListener: () => {},
      addEventListener: () => {}, removeEventListener: () => {},
      dispatchEvent: () => false,
    }));
  });

  it("lists every file type the backend restores", () => {
    expect([...EDITION_RESTORABLE_TYPES].sort()).toEqual(TYPES.map(({ type }) => type).sort());
  });

  it.each(TYPES)("restores a $type version's Before side after confirmation", async ({ type, id }) => {
    vi.mocked(api.restoreVersion).mockResolvedValue({ restored: true, version_id: "v1", resource_type: type, resource_id: id });
    await open(type, id, "before: true\n");
    const [before] = openRestore();
    expect(before).not.toHaveAttribute("aria-disabled", "true");
    fireEvent.click(before);
    const confirm = within(comparisonWindow()).getByRole("group", { name: "Restore" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Confirm Restore" }));
    await waitFor(() => expect(api.restoreVersion).toHaveBeenCalledWith("v1", "before", "v1"));
  });

  it.each(TYPES)("still refuses a $type version too large to keep", async ({ type, id }) => {
    await open(type, id, null);
    const [before] = openRestore();
    expect(before).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(before);
    expect(within(comparisonWindow()).queryByRole("group", { name: "Restore" })).toBeNull();
    expect(api.restoreVersion).not.toHaveBeenCalled();
  });
});
