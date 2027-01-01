// The records screens' test data: a project, a person, an organization and an unfiled item, with every field the server sends.
import type { S } from "./api";

export const project = (id: string, name: string, extra: Partial<S["ProjectView"]> = {}): S["ProjectView"] => ({
  id,
  version: 1,
  name,
  group: null,
  no_end: false,
  side: false,
  status: null,
  phase: null,
  target: null,
  owner: null,
  owner_name: null,
  summary: null,
  language: "en-US",
  language_own: false,
  role: "run",
  completed: false,
  spent_usd: 0,
  open_actions: 0,
  open_questions: 0,
  overdue_actions: 0,
  status_disagrees: false,
  target_passed: false,
  ...extra,
});

export const person = (id: string, name: string, extra: Partial<S["PersonView"]> = {}): S["PersonView"] => ({
  id,
  version: 1,
  name,
  role: null,
  aliases: [],
  is_pm: false,
  track_only: false,
  open_items: 0,
  waiting_on_them: 0,
  status: "active",
  how_to_reach: {},
  ...extra,
});

export const org = (id: string, name: string, people = 0): S["OrganizationView"] => ({ id, version: 1, name, aliases: [], notes: null, people, addresses: [], open_items: 0, last_contact: null, can_go: people === 0, can_join: false });

export const unfiledItem = (kind: S["UnfiledItem"]["kind"], id: string, text: string, extra: Partial<S["UnfiledItem"]> = {}): S["UnfiledItem"] => ({
  kind,
  id,
  version: 1,
  text,
  created_at: "2026-10-09T14:00:00Z",
  trust: "trusted",
  ...extra,
});

export const unfiledView = (...items: S["UnfiledItem"][]): S["UnfiledView"] => ({ count: items.length, items });
