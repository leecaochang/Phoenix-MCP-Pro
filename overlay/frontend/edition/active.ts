// The active edition: Phoenix MCP Pro. The Pro build puts this file in place of the
// Marketplace edition's; edition_active.py on the backend must agree.
import { keepPageAwakeWhileHidden, releaseAbandonedHold } from "../pro/page_suspend";
import type { EditionCapDef, EditionName, PageSuspendHold } from "./types";

export const EDITION: EditionName = "pro";

/** Names of the capabilities this edition adds. */
export type EditionCapName = "cap_file_write" | "cap_yaml_write" | "cap_esphome_write" | "cap_core_config" | "cap_debug_read";

export const EDITION_CAPS: readonly EditionCapDef<EditionCapName>[] = [
  { key: "cap_file_write", tier: "system" },
  { key: "cap_yaml_write", tier: "system" },
  { key: "cap_esphome_write", tier: "system" },
  { key: "cap_core_config", tier: "system", confirmOnly: true },
  { key: "cap_debug_read", tier: "system" },
];

/** Configuration file history types this edition can restore; core shows them as history only. */
export const EDITION_RESTORABLE_TYPES: readonly string[] = ["file", "yaml_config", "esphome_yaml"];

/** What each persona gains in Pro, all at Confirm; edition_active.py's persona_caps must agree. */
export const EDITION_PERSONA_CAPS: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  home_admin: { cap_yaml_write: "confirm", cap_file_write: "confirm", cap_esphome_write: "confirm", cap_core_config: "confirm" },
  automation_builder: { cap_yaml_write: "confirm" },
  power_user: { cap_yaml_write: "confirm" },
  dashboard_designer: { cap_file_write: "confirm" },
  esphome: { cap_esphome_write: "confirm" },
};

/** Settings > Logs offers capturing every integration's debug logs; edition_active.py names cap_debug_read for it. */
export const DEBUG_CAPTURE_ALL_SETTING: boolean = true;

/** Pro holds Home Assistant's close-hidden-pages option aside while an Agent Chat reply runs. */
export const PAGE_SUSPEND: PageSuspendHold | null = {
  keepAwake: keepPageAwakeWhileHidden,
  releaseAbandoned: releaseAbandonedHold,
};
