// The AI step of the setup guide (design 7.8), for a person who has never made an account: one recommended service, one
// alternative and "Something else" (the catalog says which; nothing here does), numbered steps for the chosen service (make
// an account, add credit, make a key, paste it), and a check that runs the moment the key is pasted, with every kind of work
// tried before anything is saved. Then one explicit question about reading work mail and notes, with the account's sign-in
// shown, the spending as a sentence, and the screen's one Continue, which saves it all. A pasted key is sent once and kept
// on this computer; the account's settings only refer to it. What a kind needs is read from its catalog entry (a key, an
// address, or a program to start), never from its name. In Settings the same form opens in a drawer (`drawer`): it adds the
// account's own name and "What is it for?" (the assistant's work, a backup, or nothing yet), checks the account for each
// kind of work it was added for with the cost shown first, and never leaves Settings.
import { cursorInField } from "../lib/cursor";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";
import { parseAmount, useAmount, useCheckCost, useSmallMoney } from "../lib/money";
import { failedText, problemText } from "../lib/problem";
import { asReference } from "../lib/secret-ref";
import { setAccountCheck } from "../lib/account-checks";
import { freshSettings, inOrder, useAfterSave } from "../lib/settings-save";
import { useToasts } from "../lib/toasts";
import { useDraftState, useRestored } from "../lib/draft";
import { useContinue, useHasContinueSlot } from "../lib/walkthrough-continue";
import { useWords } from "../lib/wording";
import { accountName, defaultName, nameFromAddress, roleOf } from "../lib/ai-accounts";
import { HARDER as HARDER_SHORT, planFor, useAccountActs, useConfirmAbove } from "../lib/ai-account-acts";
import { AiAccounts } from "./AiAccounts";
import { useSpendLine } from "./AiSpendLine";
import { domainOf } from "./SafeText";
import { Button, ButtonLink } from "../ui/Button";
import { AgentBilling } from "../ui/AgentBilling";
import { Drawer } from "../ui/Drawer";
import { DialogFooter, restoreFocus } from "./ModalPanel";
import { Icon } from "../ui/Icon";
import { Skeleton } from "../ui/Skeleton";
import { Pill } from "../ui/Pill";

import { EmptyState } from "../ui/EmptyState";
import { Select } from "../ui/Select";
import { ModelSelect } from "../ui/ModelSelect";
import { FormField } from "../ui/FormField";
import { FormBlock } from "../ui/FormBlock";
import { SearchField } from "../ui/SearchField";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { Actions } from "../ui/Actions";
import { RadioCard, RadioCards } from "../ui/RadioCard";
import { NO_RECORD_ACTS } from "../lib/act";
import { useWrite } from "../lib/write";
type Kind = S["EndpointView"];
type ModelInfo = S["AiModelView"];
type Level = "open" | "internal" | "restricted";

const LEVELS: Level[] = ["open", "internal", "restricted"];
const ACCOUNT_NAME = /^[a-z0-9][a-z0-9-]{0,40}$/;
const OTHER_KIND = "other";
/** Past this many models the list can be narrowed by typing. */
const SEARCH_ABOVE = 15;
const HARDER_SAME = "";
/** The choice in a program's model list that lets the person type a model's name. */
const OTHER_MODEL = "\u0001other";

/** A kind that has an address of its own, or is the one where the person types it; the rest are started by a command. */
const takesAddress = (kind: Kind) => kind.base_url !== "" || kind.id === OTHER_KIND;
/** A kind where the person types the address. */
const asksAddress = (kind: Kind) => takesAddress(kind) && kind.base_url === "";
/** Where what an account reads goes, in plain words, from the path the server gives (design 6.16). */
const dataPathText = (path: string | null | undefined, detail: string | null | undefined, host: string | null | undefined, t: (key: string, vars?: Record<string, string>) => string) => {
  if (path === "local") return t("welcome.ai.path.local");
  if (path === "remote") return detail === "network" ? t("welcome.ai.path.network") : t("welcome.ai.path.service", { host: host ?? "" });
  return t(detail === "address" ? "welcome.ai.path.address" : "welcome.ai.path.program");
};

/** A service the person reaches with a key, shown as a large choice of its own. */
const isService = (kind: Kind) => kind.needs_key && kind.base_url !== "" && !kind.local;
/** A command-line program the app knows how to start: the person names no command. */
const isBuiltin = (kind: Kind) => (kind.program ?? "") !== "" && !takesAddress(kind);

/** The three words a program's example models are offered by, in the order they are listed; the catalog says which example
 * is which, and the program's own name for one is only ever a hint. */
const MODEL_ROLE_ORDER = ["recommended", "stronger", "strongest", "faster"] as const;

/** A program's example models in the order they are offered: by role, then as the catalog lists the others. */
function examplesOf(kind: Kind): string[] {
  const roles = kind.model_roles ?? {};
  const rank = (name: string) => {
    const at = MODEL_ROLE_ORDER.indexOf(roles[name] as (typeof MODEL_ROLE_ORDER)[number]);
    return at < 0 ? MODEL_ROLE_ORDER.length : at;
  };
  return [...(kind.model_examples ?? [])].sort((a, b) => rank(a) - rank(b));
}

/** The model a program starts with: its recommended example, else the first one it lists. */
const firstExample = (kind: Kind): string => examplesOf(kind)[0] ?? "";

/** The harder model a program starts with: the example its preset names for harder work (where learning from corrections
 * goes), when it is another than the everyday one; otherwise the same model does everything. */
const startHarder = (kind: Kind): string => {
  const deep = kind.model_deep ?? "";
  return !kind.model_optional && deep !== "" && deep !== firstExample(kind) && (kind.model_examples ?? []).includes(deep) ? deep : HARDER_SAME;
};

/** The everyday model a chosen kind starts with: a program's recommended example, unless the program picks its own; a service's comes
 * from its list. */
const startModel = (kind: Kind): string => (isBuiltin(kind) && !kind.model_optional ? firstExample(kind) : "");

/** Whether the check of a kind runs by itself once it is chosen: it has all it needs from the person, which is nothing. */
const startsItself = (kind: Kind): boolean => !kind.needs_key && !kind.local && (kind.base_url !== "" || isBuiltin(kind));

/** An id for the settings from the name the person gave: lowercase letters, digits and dashes, free among the accounts. */
function idFrom(label: string, fallback: string, taken: Set<string>): string {
  const slug = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40).replace(/-+$/, "");
  return freeName(ACCOUNT_NAME.test(slug) ? slug : fallback, taken);
}

function freeName(id: string, taken: Set<string>): string {
  if (!taken.has(id)) return id;
  let n = 2;
  while (taken.has(`${id}-${n}`)) n += 1;
  return `${id}-${n}`;
}

type For = "work" | "backup" | "none";
/** The person's answer to "may it read your work mail and notes?"; nothing until they choose. */
type WorkData = "allow" | "not_now";
/** How the check of a new account stands: not yet made, running, passed (with the sign-in it runs as, when found), or why not. */
type Verdict =
  | { state: "idle" }
  | { state: "checking" }
  | { state: "works"; identity: string | null; unknown: string | null; note?: string | null }
  | { state: "failed"; message: string; /** The key itself was refused or missing: only then is its box marked. A service that couldn't be reached marks nothing. */ keyAtFault?: boolean; retired?: { model: string; next: string | null } };
/** What "Allow" lets a new account read: open material, the internal kind notes and meetings are, and the private kind a
 * connection to the person's own life is (a connection takes the privacy of the side it serves, 6.32). */
const ALLOWED: Level[] = ["open", "internal", "restricted"];
/** What an account added from Settings may see until the person changes it, when the person has not allowed more: open material and
 * the internal kind notes and meetings are; the private kind stays a tick the person gives. */
const DRAWER_LEVELS: Level[] = ["open", "internal"];

/** What a new account added from Settings starts with: what the person allowed in setup. Setup's "Allow" (and Allow, said later
 * to an account that waited) keeps every level of `ALLOWED` on its account, so an account holding them all is that answer; with
 * none (setup's Not now, or never asked), the account starts at `DRAWER_LEVELS`. */
export function drawerStartLevels(items: readonly { key: string; value?: unknown }[] | undefined): Level[] {
  const allowed = (items ?? []).some((i) => /^ai\.providers\.[^.]+\.allowed_data$/.test(i.key) && Array.isArray(i.value) && ALLOWED.every((l) => (i.value as unknown[]).includes(l)));
  return allowed ? ALLOWED : DRAWER_LEVELS;
}

export function WelcomeAi(props: {
  local: boolean;
  done: boolean;
  /** Set in Settings' drawer: the form asks what the account is for and the list and the guide's test are left out. */
  drawer?: { onAdded: () => void; onCancel: () => void; onDirty?: (dirty: boolean) => void };
}) {
  const { t, tn, has } = useWords();
  const money = useSmallMoney();
  const checkCost = useCheckCost();
  const amount = useAmount();
  const client = useQueryClient();
  const write = useWrite();
  const afterSave = useAfterSave();
  const acts = useAccountActs();
  const confirmAbove = useConfirmAbove();
  const [askedGo, setAskedGo] = useState(false);
  const { push } = useToasts();
  const drawer = props.drawer;
  // Check looks again for the installed apps; every other read uses the look made when the app started.
  const lookAgain = useRef(false);
  const endpoints = useQuery({
    queryKey: ["ai-endpoints"],
    queryFn: () => {
      const again = lookAgain.current;
      lookAgain.current = false;
      return again ? api.endpointsRechecked() : api.endpoints();
    },
  });
  const found = useQuery({ queryKey: ["ai-local"], queryFn: api.aiLocal });
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts });
  // This tab lost its sign-in: nothing here can load or be saved, so the hint says that and not "something above".
  const signedOut = [settings, accounts, endpoints].some((q) => q.error instanceof ApiError && q.error.status === 401);
  // The size of a check: what checking the new account costs, said on the drawer's button and, in setup, beside how the check went.
  const checkSize = useQuery({ queryKey: ["ai-check-size"], queryFn: api.aiCheckSize });
  // What is typed in the guide stays as a draft in this tab until the account is added, so a reload brings it back. A pasted
  // key is never kept; the drawer in Settings keeps nothing.
  const keepDraft = !props.drawer;
  const [labelText, setLabelText] = useDraftState("ai", "label", "", keepDraft);
  const [labelTouched, setLabelTouched] = useDraftState("ai", "label-touched", false, keepDraft);
  const [forWhat, setForWhat] = useState<For | null>(null);
  const [kindId, setKindId] = useDraftState("ai", "service", "", keepDraft);
  const [usingFound, setUsingFound] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [modelsOpen, setModelsOpen] = useState(false);
  const [address, setAddress] = useDraftState("ai", "address", "", keepDraft);
  // An http:// address on the person's own network: the server asks for a yes to it before anything is sent there. Both are
  // kept as the address they were said for, so another address is asked about again.
  const [unprotectedAsked, setUnprotectedAsked] = useState("");
  const [unprotectedTaken, setUnprotectedTaken] = useState("");
  const takesUnprotected = (typed: string, taken = unprotectedTaken) => (typed !== "" && taken === typed ? { accept_unencrypted: true } : {});
  const [key, setKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [keyRef, setKeyRef] = useDraftState("ai", "key-reference", "", keepDraft);
  // After the fields above, so it knows whether any of them started from what was typed before.
  const restoredDraft = useRestored("ai") && keepDraft;
  const [models, setModels] = useState<ModelInfo[] | null>(null);
  const [listProblem, setListProblem] = useState("");
  /** The model list was refused for the key itself (not recognized, or none given): only then is the key box marked. */
  const [listKeyAtFault, setListKeyAtFault] = useState(false);
  const [listing, setListing] = useState(false);
  const [filter, setFilter] = useState("");
  const [everyday, setEveryday] = useState("");
  const [harder, setHarder] = useState(HARDER_SAME);
  // The person picked a model from the list themselves: the list stays on screen, and nothing says the app picked one.
  const [ownPick, setOwnPick] = useState(false);
  // In the guide a new account reads open material only until the person answers its question; the drawer starts at what setup allowed.
  const startLevels: Level[] = props.drawer ? drawerStartLevels(settings.data?.items) : ["open"];
  const [levels, setLevels] = useState<Level[]>(startLevels);
  // The settings can arrive after the form opened: untouched levels follow what they say; levels the person changed stay.
  const [levelsFrom, setLevelsFrom] = useState(startLevels.join());
  if (levelsFrom !== startLevels.join()) {
    setLevelsFrom(startLevels.join());
    if (levels.join() === levelsFrom) setLevels(startLevels);
  }
  const [workData, setWorkData] = useState<WorkData | null>(null);
  const [verdict, setVerdict] = useState<Verdict>({ state: "idle" });
  const [elseOpen, setElseOpen] = useState(false);
  /** What the person typed for the price of a model nothing lists a price for, by model id. */
  const [prices, setPrices] = useState<Record<string, { read: string; write: string }>>({});
  /** The person said the account costs nothing more per run, so no price is asked for. */
  const [flat, setFlat] = useState(false);
  /** A command-line agent's answer to subscription or pay-per-use key; null until given, when its runs count as money. */
  const [agentFlat, setAgentFlat] = useState<boolean | null>(null);
  // Which of the three lines under Something else is open: null until one is pressed (the chosen kind's line is open then).
  const [openGroup, setOpenGroup] = useState<string | null>(null);
  // Setup makes the account the assistant's own while none does the work yet; another account is added from Settings.
  const useForWork = !props.done;
  const [customModel, setCustomModel] = useState(false);
  const [command, setCommand] = useState("");
  const [packetVia, setPacketVia] = useState<"stdin" | "file">("stdin");
  const [outputVia, setOutputVia] = useState<"stdout" | "outbox">("stdout");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState<string | null>(null);
  // Once the step has an account its accounts lead and another is added in a panel; these are that panel's state.
  const [adding, setAdding] = useState(false);
  const [addDirty, setAddDirty] = useState(false);
  const addButton = useRef<HTMLButtonElement>(null);
  const [results, setResults] = useState<S["AiTestResult"][] | null>(null);
  const [testProblem, setTestProblem] = useState("");
  const [testing, setTesting] = useState(false);
  const lookup = useRef(0);
  const retiredIds = useRef(new Set<string>());
  const verifying = useRef(0);
  /** The key the last check was made with, so the box changing to that same key (a paste) doesn't undo the check. */
  const verifiedKey = useRef("");
  /** The same for the place a kept key is named (a hosted app), so leaving that box unchanged checks nothing again. */
  const verifiedWhere = useRef("");

  const kind = endpoints.data?.find((e) => e.id === kindId);
  const server = usingFound ? found.data?.find((s) => s.endpoint === kindId) : undefined;
  const agent = kind ? !takesAddress(kind) : false;
  // A program the app knows picks its command for itself; any other command-line agent asks for one.
  const builtin = !!kind && isBuiltin(kind);
  const generic = agent && !builtin;
  const examples = builtin ? examplesOf(kind) : [];
  // Each example is named by what it is for with its own name beside it, as the catalog lists it ("Stronger: <name>"); one the
  // catalog gives no role is shown by its name alone. Nothing is numbered.
  const roleLabel = (model: string) => {
    const role = kind?.model_roles?.[model];
    const name = kind?.model_labels?.[model] ?? model;
    return role ? t("welcome.ai.model_named", { role: t(`welcome.ai.role.${role}`), model: name }) : name;
  };
  const optional = builtin && !!kind.model_optional;
  // The program picks its own model when none is named and the person has not typed one.
  const programPicks = optional && !customModel && everyday.trim() === "";
  // A service's models can be listed when it has an address of its own or this app can reach a typed one.
  const canList = !!kind && !agent && !server && (kind.base_url !== "" || props.local);
  const hasKeyField = !!kind && !agent && !server && !kind.local && (kind.needs_key || asksAddress(kind));
  const taken = new Set([
    ...(settings.data?.items ?? []).flatMap((i) => (i.key.startsWith("ai.providers.") ? [i.key.split(".")[2]] : [])),
    ...(accounts.data ?? []).map((a) => a.name),
  ]);
  // The name the person sees: theirs, else the service's name and "account", numbered when that is taken.
  const labels = new Set((accounts.data ?? []).map((a) => accountName(a, endpoints.data?.find((e) => e.id === a.kind), t)));
  const defaultLabel = (() => {
    if (!kind) return "";
    // Named for the service when the address typed is a host and a port (a server on this computer or a private network).
    const fallback = defaultName(kind, t);
    const base = asksAddress(kind) && address.trim() ? nameFromAddress(address.trim(), fallback) : fallback;
    let n = 2;
    let found = base;
    while (labels.has(found)) found = `${base} ${n++}`;
    return found;
  })();
  const shownLabel = labelTouched ? labelText : defaultLabel;
  // The id in the settings: typed under Advanced in the guide, made from the name in the drawer.
  // Left as suggested in the guide, the id stays the kind's own; a name the person typed makes its own.
  const accountId = kind ? (drawer || labelTouched ? idFrom(shownLabel, kind.id, taken) : freeName(kind.id, taken)) : "";

  const list: ModelInfo[] = server ? server.models.map((id) => ({ id })) : (models ?? []);
  const asked = models !== null || listProblem !== "";
  // A model the service lists no price for, that the app's own table has none for either, is asked for its price: without
  // one the spending limits can't count its runs. A service on this computer, a program and a listed price (even none to
  // pay) are never asked.
  const usedModels = [
    { short: "everyday", id: everyday.trim() },
    ...(harder !== HARDER_SAME && harder !== everyday ? [{ short: "harder", id: harder }] : []),
  ].filter((m) => m.id !== "");
  const mayBeUnpriced =
    !!kind && !agent && !server && !kind.local && !programPicks
      ? usedModels.filter((m) => {
          const info = list.find((l) => l.id === m.id);
          return info?.input_per_million == null || info?.output_per_million == null;
        })
      : [];
  const typedAddress = kind && asksAddress(kind) ? address.trim() : "";
  const priceAsk = useQuery({
    queryKey: ["ai-prices-missing", kind?.id ?? "", typedAddress, mayBeUnpriced.map((m) => m.id).join("\u0001")],
    queryFn: () => api.aiPricesMissing({ endpoint: kind?.id ?? "", models: mayBeUnpriced.map((m) => m.id), ...(typedAddress ? { base_url: typedAddress } : {}) }),
    enabled: mayBeUnpriced.length > 0,
  });
  const unpriced = mayBeUnpriced.filter((m) => priceAsk.data?.unpriced.includes(m.id));
  const priceOf = (id: string) => ({ read: prices[id]?.read ?? "", write: prices[id]?.write ?? "" });
  const priceNumbers = (id: string) => {
    const got = priceOf(id);
    const read = got.read.trim() === "" ? null : parseAmount(got.read);
    const write = got.write.trim() === "" ? null : parseAmount(got.write);
    return read != null && write != null && read >= 0 && write >= 0 ? { input_per_million: read, output_per_million: write } : null;
  };
  /** Nothing says yet whether a price is missing, or every missing one has been given. */
  const pricesGiven = (mayBeUnpriced.length === 0 || priceAsk.isSuccess || priceAsk.isError) && (flat || unpriced.every((m) => priceNumbers(m.id) !== null));
  const manualModel = builtin
    ? examples.length === 0 && !optional
    : generic || (!!kind && !server && (!canList || (asked && !listProblem && list.length === 0)));
  const showModels = !!kind && (agent || !!server || !canList || asked);
  const shown = filter.trim() ? list.filter((m) => m.id.toLowerCase().includes(filter.trim().toLowerCase())) : list;
  // Nothing in the list matches what was typed: there is no model to pick until the search changes.
  const noMatch = !manualModel && !builtin && list.length > 0 && shown.length === 0;

  // A typed key or name is unsaved text; in the drawer it is asked about before closing, and the cursor starts in the first main field, the choice of service.
  const typed = key.trim() !== "" || keyRef.trim() !== "" || labelTouched;
  const onDirty = drawer?.onDirty;
  useEffect(() => {
    onDirty?.(typed);
  }, [typed, onDirty]);
  const firstKind = useRef<HTMLDivElement>(null);
  const kindsShown = !!endpoints.data?.length;
  useEffect(() => {
    if (!drawer || !kindsShown) return;
    // After the drawer has taken focus itself, which it does as it opens.
    const frame = window.requestAnimationFrame(() => {
      const kinds = firstKind.current;
      const form = kinds?.closest<HTMLElement>("[role=dialog], form") ?? kinds;
      // A late frame never takes the cursor from a field the person already went to.
      if (!kinds || (form && cursorInField(form))) return;
      kinds.querySelector<HTMLInputElement>('input[name^="ai-kind"]')?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
    // Only when the choices first appear.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kindsShown]);

  // Where the cursor goes once a service is chosen or let go: to the chosen service's heading, at the top of its form, or back to
  // the card that was chosen, so it is never left on the page's body when the list or the form is replaced.
  const focusAfter = useRef<"form" | { card: string } | null>(null);
  const chosenHeading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    const target = focusAfter.current;
    if (!target) return;
    focusAfter.current = null;
    if (target === "form") {
      chosenHeading.current?.focus();
      return;
    }
    const radios = Array.from(document.querySelectorAll<HTMLInputElement>('input[type=radio][name^="ai-kind"]'));
    (radios.find((r) => r.value === target.card) ?? radios.find((r) => r.value === "") ?? radios[0])?.focus();
  }, [kindId]);

  const keyArgs = (over?: { key?: string }) => {
    const pasted = (over?.key ?? key).trim();
    if (props.local && pasted) return { key: pasted };
    if (keyRef.trim()) return { key_ref: asReference(keyRef) };
    return {};
  };

  /** Ask the service for its models. A newer question, or a different choice, makes an older answer irrelevant (null). */
  const check = async (picked: Kind, over?: { key?: string; address?: string; accepted?: string }): Promise<{ models: ModelInfo[]; problem: string; problemKind?: string; suggested?: string; suggestedHarder?: string } | null> => {
    const mine = ++lookup.current;
    setListing(true);
    setListProblem("");
    setListKeyAtFault(false);
    const body: S["AiModelsAsk"] = { endpoint: picked.id, ...keyArgs(over) };
    if (asksAddress(picked)) {
      body.base_url = (over?.address ?? address).trim();
      Object.assign(body, takesUnprotected(body.base_url, over?.accepted));
    }
    try {
      const answer = await api.aiModels(body);
      if (mine !== lookup.current) return null;
      // A model this account's check found retired stays out of the list for the rest of the setup.
      const got = (answer.models ?? []).filter((m) => !retiredIds.current.has(m.id));
      // Only the app's suggestion is chosen for the person, never the list's first model: a service lists its newest
      // and dearest first.
      const suggested = got.some((m) => m.id === answer.suggested) ? (answer.suggested as string) : "";
      // The harder work (learning from corrections) starts on the stronger model the app suggests, when it is
      // another than the everyday one; the person can still choose the same model for everything.
      const suggestedHarder = got.some((m) => m.id === answer.suggested_harder) && answer.suggested_harder !== suggested ? (answer.suggested_harder as string) : HARDER_SAME;
      setModels(got);
      setListProblem(answer.problem ?? "");
      setListKeyAtFault(answer.problem_kind === "auth" || answer.problem_kind === "no_key");
      if (answer.problem_kind === "own_network") setUnprotectedAsked(body.base_url ?? "");
      setFilter("");
      if (!got.some((m) => m.id === everyday)) setOwnPick(false);
      if (got.length) {
        setEveryday((cur) => (got.some((m) => m.id === cur) ? cur : suggested));
        setHarder((cur) => (got.some((m) => m.id === cur) ? cur : suggestedHarder));
      }
      return { models: got, problem: answer.problem ?? "", problemKind: answer.problem_kind ?? undefined, suggested, suggestedHarder };
    } catch (err) {
      if (mine !== lookup.current) return null;
      const problem = err instanceof ApiError && err.detail ? err.detail : problemText(err, t);
      setModels(null);
      setListProblem(problem);
      return { models: [], problem };
    } finally {
      if (mine === lookup.current) setListing(false);
    }
  };

  /** The check of a new account, run the moment its key is pasted (or its address or program is given): every kind of work is
   * tried with the exact settings it will use, before anything is saved. Says "works" with the sign-in it runs as, or why it
   * doesn't, in words that fit the kind of account. The values the screen has only just set are passed in `over`. */
  const verify = async (
    picked: Kind,
    over: {
      key?: string;
      address?: string;
      accepted?: string;
      command?: string;
      model?: string;
      everyday?: string;
      harder?: string;
      found?: boolean;
      packetVia?: "stdin" | "file";
      outputVia?: "stdout" | "outbox";
    } = {},
  ) => {
    const mine = ++verifying.current;
    verifiedKey.current = (over.key ?? key).trim();
    verifiedWhere.current = keyRef.trim();
    const asAgent = !takesAddress(picked);
    const typedAddress = (over.address ?? address).trim();
    const typedKey = (over.key ?? key).trim();
    const typedCommand = (over.command ?? command).trim();
    const waiting =
      (picked.needs_key && !typedKey && keyRef.trim() === "") ||
      (asksAddress(picked) && !typedAddress) ||
      (asAgent && !isBuiltin(picked) && !typedCommand);
    if (waiting) {
      setVerdict({ state: "idle" });
      return;
    }
    if (isBuiltin(picked) && picked.installed === false) {
      setVerdict({ state: "idle" });
      return;
    }
    setVerdict({ state: "checking" });
    let first = over.everyday ?? over.model ?? everyday;
    let second = over.harder ?? harder;
    const onFound = over.found ?? (usingFound && picked.id === kindId);
    if (!asAgent && !onFound && (picked.base_url !== "" || props.local) && over.everyday === undefined) {
      const got = await check(picked, { key: over.key, address: over.address, accepted: over.accepted });
      if (mine !== verifying.current) return;
      if (!got || got.problem) {
        setVerdict({ state: "failed", message: got?.problem ?? t("welcome.ai.check_failed"), keyAtFault: got?.problemKind === "auth" || got?.problemKind === "no_key" });
        return;
      }
      if (got.models.length) {
        first = got.models.some((m) => m.id === first) ? first : (got.suggested ?? "");
        second = got.models.some((m) => m.id === second) ? second : (got.suggestedHarder ?? HARDER_SAME);
      }
    }
    // A program that picks its own model is checked on the account's own first one.
    const picksItself = isBuiltin(picked) && !!picked.model_optional && !customModel && first.trim() === "";
    if (!picksItself && first.trim() === "") {
      // A model that has to be named by hand is asked for first: nothing is checked on a name that isn't there.
      setVerdict({ state: "idle" });
      return;
    }
    const named = second !== HARDER_SAME && second !== first ? second : "";
    const asked: S["AiAccountCheck"] = {
      endpoint: picked.id,
      ...(props.local && typedKey ? { key: typedKey } : keyRef.trim() ? { key_ref: asReference(keyRef) } : {}),
      models: picksItself ? { default: "default" } : named ? { everyday: first.trim(), harder: named } : { everyday: first.trim() },
      use: picksItself ? {} : { routine: "everyday", deep: named ? "harder" : "everyday" },
    };
    if (asksAddress(picked)) Object.assign(asked, { base_url: typedAddress }, takesUnprotected(typedAddress, over.accepted));
    if (asAgent && !isBuiltin(picked)) asked.agent = { command: typedCommand.split(/\s+/), packet_via: over.packetVia ?? packetVia, output_via: over.outputVia ?? outputVia };
    try {
      const answer = await api.checkAccount(asked);
      if (mine !== verifying.current) return;
      if (answer.reason === "own_network") setUnprotectedAsked(typedAddress);
      setVerdict(
        answer.ok
          ? { state: "works", identity: answer.identity ?? null, unknown: answer.identity_unknown ?? null, note: answer.program_note ?? null }
          : answer.reason === "model_retired" && answer.model
            ? { state: "failed", message: answer.message, retired: { model: answer.model, next: answer.next_model ?? null } }
            : { state: "failed", message: answer.message, keyAtFault: answer.reason === "key_refused" || answer.reason === "key_missing" },
      );
      if (!answer.ok && answer.reason === "model_retired" && answer.model) {
        retiredIds.current.add(answer.model);
        setModels((cur) => (cur ? cur.filter((m) => m.id !== answer.model) : cur));
      }
    } catch (err) {
      if (mine !== verifying.current) return;
      setVerdict({ state: "failed", message: err instanceof ApiError && err.detail ? err.detail : problemText(err, t) });
    }
  };

  const reset = (picked: Kind) => {
    lookup.current += 1;
    setKindId(picked.id);
    setAddress(picked.base_url);
    setKey("");
    setShowKey(false);
    setKeyRef("");
    setModels(null);
    setListProblem("");
    setListKeyAtFault(false);
    setListing(false);
    setFilter("");
    setEveryday(startModel(picked));
    setCustomModel(false);
    setHarder(startHarder(picked));
    setOwnPick(false);
    // A new account reads what the form starts with until the person says more (the question on the step, or a tick in the form).
    setLevels(startLevels);
    setWorkData(null);
    verifying.current += 1;
    setVerdict({ state: "idle" });
    setProblem("");
  };

  /** "Something else" opened over a chosen service: the chosen service is let go, with what was typed for it, so the guide
   * on screen is never the previous choice's and only one card is selected. */
  const chooseSomethingElse = () => {
    if (kind && featured.includes(kind)) {
      lookup.current += 1;
      verifying.current += 1;
      setKindId("");
      setKey("");
      setShowKey(false);
      setKeyRef("");
      setModels(null);
      setListProblem("");
      setListKeyAtFault(false);
      setListing(false);
      setEveryday("");
      setHarder(HARDER_SAME);
      setOwnPick(false);
      setLevels(startLevels);
      setWorkData(null);
      setVerdict({ state: "idle" });
      setProblem("");
    }
    setElseOpen(true);
  };

  /** Step two's way back to step one: the chosen service is let go, with what was typed for it, and the list shows again. */
  const backToList = () => {
    focusAfter.current = kindId ? { card: kindId } : null;
    lookup.current += 1;
    verifying.current += 1;
    setKindId("");
    setUsingFound(false);
    setKey("");
    setShowKey(false);
    setKeyRef("");
    setModels(null);
    setListProblem("");
    setListKeyAtFault(false);
    setListing(false);
    setEveryday("");
    setHarder(HARDER_SAME);
    setOwnPick(false);
    setLevels(startLevels);
    setWorkData(null);
    setVerdict({ state: "idle" });
    setProblem("");
    setAdded(null);
    setElseOpen(false);
  };

  const choose = (id: string) => {
    const picked = endpoints.data?.find((e) => e.id === id);
    if (!picked) return;
    focusAfter.current = "form";
    reset(picked);
    setUsingFound(false);
    if (!isService(picked) && !isBuiltin(picked)) setMoreOpen(true);
    setElseOpen(!picked.recommended && !picked.alternative);
    if (!drawer) {
      if (startsItself(picked)) void verify(picked, { model: startModel(picked), harder: startHarder(picked) });
      return;
    }
    // A service with an address and no key needs nothing more from the person: its models are listed at once.
    if (picked.base_url !== "" && !picked.needs_key && !picked.local) void check(picked, {});
  };

  // A choice brought back by a reload, or by coming back to the step, starts as choosing it does: a program's models are set in
  // the form, and what needs nothing more from the person is checked. Any other kind waits for its key or address.
  const broughtBack = useRef(keepDraft ? kindId : "");
  useEffect(() => {
    if (!endpoints.data || !broughtBack.current) return;
    const picked = endpoints.data.find((e) => e.id === broughtBack.current);
    broughtBack.current = "";
    if (!picked || picked.id !== kindId || !startsItself(picked)) return;
    setEveryday(startModel(picked));
    setHarder(startHarder(picked));
    void verify(picked, { model: startModel(picked), harder: startHarder(picked) });
    // Only when the kinds first arrive.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [endpoints.data]);

  /** Check on a program: the model it checks is the one the form holds, the person's own choice when there is one. */
  const checkProgram = (picked: Kind) => {
    const model = everyday.trim() !== "" || customModel ? everyday : startModel(picked);
    setEveryday(model);
    void verify(picked, { model, harder });
  };

  const chooseFound = (endpoint: string) => {
    const picked = endpoints.data?.find((e) => e.id === endpoint);
    const running = found.data?.find((s) => s.endpoint === endpoint);
    if (!picked || !running) return;
    focusAfter.current = "form";
    reset(picked);
    setUsingFound(true);
    setEveryday(running.models[0] ?? "");
    if (!drawer) void verify(picked, { found: true, model: running.models[0] ?? "" });
  };

  /** Enter in a key or address field runs the check, as pressing the button does; it never adds the account. */
  const enterChecks = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
    e.preventDefault();
    if (!kind) return;
    const field = e.currentTarget.id;
    if (drawer) {
      if (canCheck) void check(kind);
    } else void verify(kind, field === "ai-key" ? { key: e.currentTarget.value } : field === "ai-address" ? { address: e.currentTarget.value } : {});
  };

  const keyReady = !kind?.needs_key || !!server || key.trim() !== "" || keyRef.trim() !== "";
  const canCheck =
    canList && !listing && keyReady && (!kind || !asksAddress(kind) || address.trim() !== "");

  const ready =
    !!kind &&
    ACCOUNT_NAME.test(accountId) && shownLabel.trim() !== "" &&
    (programPicks || everyday.trim() !== "") &&
    !noMatch &&
    levels.length > 0 &&
    (generic ? command.trim() !== "" : builtin || !takesAddress(kind) || address.trim() !== "") &&
    (agent || keyReady) &&
    pricesGiven &&
    !!settings.data &&
    !busy;

  // In the drawer one button checks the key and adds the account: while the service's models are not listed yet (or the last
  // listing failed), it lists them first and goes on with the suggested ones.
  const listFirst = !!drawer && !!kind && canList && everyday.trim() === "" && (models === null || listProblem !== "");
  const drawerReady = listFirst
    ? ACCOUNT_NAME.test(accountId) && shownLabel.trim() !== "" && levels.length > 0 && keyReady && (!kind || !asksAddress(kind) || address.trim() !== "") && !!settings.data && !busy && !listing
    : ready;

  /** Tests every account the assistant's work uses; the lines say how each kind of work answered. Null when it couldn't run. */
  const test = async (): Promise<S["AiTestResult"][] | null> => {
    setTesting(true);
    setTestProblem("");
    setResults(null);
    // The account's row says it is being checked, so it never reads "Not tested yet" between its save and its result.
    if (guide && accountId) setAccountCheck(accountId, { running: "routine", failed: null });
    try {
      const found = await write(() => api.testAi(), NO_RECORD_ACTS.checkAccount);
      setResults(found);
      return found;
    } catch (err) {
      setTestProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      return null;
    } finally {
      if (guide && accountId) setAccountCheck(accountId, null);
      setTesting(false);
    }
  };

  // What the new account is for, in the drawer: the assistant's work when nothing does it yet, a backup once something does.
  const mains = (accounts.data ?? []).filter((a) => roleOf(a) === "work");
  const mainName = mains[0] ? accountName(mains[0], endpoints.data?.find((e) => e.id === mains[0].kind), t) : "";
  const chosenFor: For = forWhat ?? (mains.length ? "backup" : "work");

  /** Why the drawer's button can't be pressed yet, in words; nothing when it can. */
  const drawerWhy = (() => {
    if (!drawer || !kind || drawerReady || busy || listing) return "";
    if (shownLabel.trim() === "") return t("ai_add.why.name");
    if (generic && command.trim() === "") return t("welcome.advanced.why_command");
    if (asksAddress(kind) && address.trim() === "") return t("welcome.ai.why.address");
    if (agent ? false : !keyReady) return t("welcome.ai.why.key");
    if (!listFirst && !programPicks && everyday.trim() === "") return t(manualModel || builtin ? "welcome.ai.why.model" : "ai_add.why.models");
    if (noMatch) return t("welcome.ai.model_none");
    if (levels.length === 0) return t("ai_add.why.levels");
    if (!pricesGiven) return t("welcome.ai.why.price");
    if (signedOut) return t("error.signed_out");
    if (!settings.data) return t("ai_add.why.loading");
    return t("ai_add.why.other");
  })();

  /** About what checking the new account costs: the check's calls priced with the dearest model it will use. */
  const costOf = (daily: string, hard: string, among: ModelInfo[]): number | null => {
    if (!checkSize.data || agent || server) return null;
    const second = hard !== HARDER_SAME && hard !== daily ? hard : "";
    const used = [daily, ...(second ? [second] : [])].map((id) => among.find((m) => m.id === id));
    if (used.some((m) => m?.input_per_million == null || m?.output_per_million == null)) return null;
    return Math.max(...used.map((m) => ((m?.input_per_million ?? 0) * checkSize.data.input_tokens + (m?.output_per_million ?? 0) * checkSize.data.output_tokens) / 1e6));
  };
  const checkUsd = costOf(everyday, harder, list);

  // A check that would cost more than the person asked to be asked about waits for a second press, with its cost shown.
  const overLimit = !!drawer && chosenFor !== "none" && checkUsd != null && checkUsd > confirmAbove;
  const addOrAsk = async () => {
    if (listFirst && kind) {
      // The key is checked by listing the service's models; the account is added at once with the ones the app suggests. A
      // refusal, no suggestion, a model with no known price or a check above the person's limit stops here, with that on screen.
      const got = await check(kind);
      if (!got || got.problem || !got.suggested) return;
      const second = got.suggestedHarder ?? HARDER_SAME;
      const priced = (id: string) => {
        const m = got.models.find((x) => x.id === id);
        return m?.input_per_million != null && m?.output_per_million != null;
      };
      const unlisted = [got.suggested, ...(second !== HARDER_SAME ? [second] : [])].filter((id) => !priced(id));
      if (unlisted.length > 0) {
        try {
          const missing = await api.aiPricesMissing({ endpoint: kind.id, models: unlisted, ...(asksAddress(kind) && address.trim() ? { base_url: address.trim() } : {}) });
          if (missing.unpriced.length > 0) return;
        } catch {
          return;
        }
      }
      const cost = costOf(got.suggested, second, got.models);
      if (chosenFor !== "none" && cost != null && cost > confirmAbove) {
        setAskedGo(true);
        return;
      }
      setAskedGo(false);
      void add({ everyday: got.suggested, harder: second });
      return;
    }
    if (overLimit && !askedGo) {
      setAskedGo(true);
      return;
    }
    setAskedGo(false);
    void add();
  };

  /** Saves the account. In the guide it then tests it and says whether the work is ready (true), so Continue can go on. */
  const add = async (over: { everyday?: string; harder?: string } = {}): Promise<boolean> => {
    if (!kind || !settings.data) return false;
    const daily = over.everyday ?? everyday;
    const hard = over.harder ?? harder;
    const second = hard !== HARDER_SAME && hard !== daily ? hard : "";
    const body: S["AiAccountAdd"] = {
      name: accountId,
      label: shownLabel.trim(),
      adapter: kind.adapter,
      endpoint: kind.id,
      models: programPicks ? {} : second ? { everyday: daily.trim(), harder: second } : { everyday: daily.trim() },
      allowed_data: levels,
      // Read on the server's own settings when the add is made (see below).
      fingerprint: settings.data.fingerprint,
    };
    // Not now is kept with the account, so Today offers the yes again until the person gives it.
    if (guide && workData === "not_now") body.work_data = "not_now";
    const asWork = drawer ? chosenFor === "work" : useForWork;
    // With no model named there is no short name to point at, so the account's own first model does the work.
    if (asWork) {
      if (programPicks) body.use_for = ["routine", "deep"];
      else body.use = { routine: "everyday", deep: second ? "harder" : "everyday" };
    }
    if (takesAddress(kind) && address.trim()) Object.assign(body, { base_url: address.trim() }, takesUnprotected(address.trim()));
    // A price the person gave is kept with the account, by the model's short name.
    if (agent && agentFlat !== null) body.flat_rate = agentFlat;
    else if (unpriced.length > 0 && flat) body.flat_rate = true;
    else {
      for (const m of unpriced) {
        const given = priceNumbers(m.id);
        if (given) body.prices = { ...body.prices, [m.short]: given };
      }
    }
    if (generic) {
      body.agent = { command: command.trim().split(/\s+/), packet_via: packetVia, output_via: outputVia };
    } else if (!agent) {
      Object.assign(body, keyArgs());
    }
    setBusy(true);
    setProblem("");
    try {
      // In order with the other saves, on the settings as they are now: an earlier account's checks save their own changes (a backup
      // kept, a model remembered) and an add made on the settings the form loaded with would be refused as out of date for them.
      const saved = await inOrder(async () => api.addAccount({ ...body, fingerprint: (await freshSettings(client)).fingerprint }));
      setKey("");
      setKeyRef("");
      setResults(null);
      setAdded(accountId);
      // The next suggested name looks at the accounts as they are now, so a second account of this kind gets -2.
      setLabelText("");
      setLabelTouched(false);
      if (drawer) {
        const shown = body.label ?? accountId;
        // The toast is made at once; the screens' reads after it never hold the button or the form.
        void afterSave(saved, { message: t(asWork ? "ai_add.done_main" : "ai_add.done", { name: shown }) }).catch(() => undefined);
        // The form is done: it closes now, and the checks go on after it. Each kind of work it was added for is checked with
        // the exact settings, so a failure is said; the account's row shows the checks as they run (`lib/account-checks`),
        // and one toast says how they ended.
        const shorts = programPicks ? { everyday: "default", deep: "default" } : { everyday: "everyday", deep: second ? HARDER_SHORT : "everyday" };
        const plan: [string, string][] = [
          ["routine", shorts.everyday],
          ["deep", shorts.deep],
        ];
        const replaced = mains;
        const forBackup = chosenFor === "backup";
        drawer.onAdded();
        void (async () => {
          const step = (name: string) => (tier: string) => setAccountCheck(name, { running: tier, failed: null });
          const ended = (name: string, bad: S["AiTestResult"] | null) =>
            setAccountCheck(name, bad ? { running: null, failed: { detail: bad.detail ?? "", tiers: plan.map(([tier]) => tier), result: bad } } : null);
          try {
            if (forBackup) {
              const bad = await acts.standIn(accountId, plan, t("ai_accounts.backup_set", { name: shown }), step(accountId));
              ended(accountId, bad);
              if (bad) push({ message: t("ai_add.check_failed", { name: shown, detail: bad.detail }), tone: "warn" });
            } else {
              // An account that does no work yet is checked too, so its row never waits for a button to be pressed.
              const bad = await acts.failing(accountId, plan, step(accountId));
              ended(accountId, bad);
              if (bad) push({ message: t("ai_add.check_failed", { name: shown, detail: bad.detail }), tone: "warn" });
              // The account it replaces stays as its backup when it passes its own check, so the work is never left with nothing.
              for (const prev of asWork ? replaced : []) {
                const prevPlan = planFor(prev, prev.used_for);
                const prevName = accountName(prev, endpoints.data?.find((e) => e.id === prev.kind), t);
                const prevBad = await acts.failing(prev.name, prevPlan, step(prev.name));
                setAccountCheck(prev.name, null);
                if (prevBad) {
                  push({ message: t("ai_accounts.main_made_not_kept", { name: shown, previous: prevName }), tone: "warn" });
                } else {
                  await acts.save(
                    (fingerprint) => api.changeAccount(prev.name, { fingerprint, backup: Object.fromEntries(prevPlan) }),
                    t("ai_accounts.main_made_kept", { name: shown, previous: prevName }),
                  );
                }
              }
            }
          } catch (err) {
            // Nothing is left on the row that would say a check is still running.
            for (const name of [accountId, ...replaced.map((a) => a.name)]) setAccountCheck(name, null);
            push({ message: failedText(err, t), tone: "warn" });
          }
          await client.invalidateQueries({ queryKey: ["ai-accounts"] });
          await client.invalidateQueries({ queryKey: ["setup"] });
        })();
        return true;
      }
      await afterSave(saved, { message: t("welcome.ai.added", { name: shownLabel.trim() }) });
      await client.invalidateQueries({ queryKey: ["ai-accounts"] });
      await client.invalidateQueries({ queryKey: ["setup"] });
      const tried = await test();
      return !!tried && tried.length > 0 && tried.every((r) => r.ok);
    } catch (err) {
      // The typed values stay, so a correction is one edit away. A changed file means the form is out of date.
      if (err instanceof ApiError && err.status === 409) void client.invalidateQueries({ queryKey: ["settings"] });
      if (err instanceof ApiError && err.needs === "accept-unencrypted") setUnprotectedAsked(address.trim());
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      return false;
    } finally {
      setBusy(false);
    }
  };

  // One line per kind of work: the work, the account that does it, and whether it answered, in words and a mark.
  const rows = (results ?? []).map((r) => {
    const outcome = r.ok ? t("welcome.ai.answered") : r.detail ? t("welcome.ai.failed", { detail: r.detail }) : t("welcome.ai.failed_plain");
    const work = has(`welcome.ai.tier.${r.tier}`) ? t(`welcome.ai.tier.${r.tier}`) : r.tier;
    const text = t(r.main ? "welcome.ai.result" : "welcome.ai.result_backup", { work, account: r.account, outcome });
    return { key: `${r.tier}:${r.account}:${r.main}`, ok: r.ok, text, note: r.program_note ?? null };
  });

  const all = endpoints.data ?? [];
  const guide = !drawer;
  const foundIds = new Set((found.data ?? []).map((s) => s.endpoint));
  const services = all.filter((k) => isService(k));
  // In the guide the catalog says which service to offer first and which beside it; the rest are "Something else".
  const recommended = guide ? services.find((k) => k.recommended) : undefined;
  const alternative = guide ? services.find((k) => k.alternative && k !== recommended) : undefined;
  const featured = [recommended, alternative].filter((k): k is Kind => !!k);
  const gated = featured.length > 0;
  const restServices = services.filter((k) => !featured.includes(k));
  const apps = all.filter((k) => isBuiltin(k) && !foundIds.has(k.id));
  const others = all.filter((k) => !isService(k) && !isBuiltin(k) && !foundIds.has(k.id));
  // The command-line agent that needs a command typed comes last.
  const more = [...others.filter((k) => takesAddress(k)), ...others.filter((k) => !takesAddress(k))];
  // Something else is open while the person chose it or one of the kinds under it.
  const elseShown = !gated || elseOpen || (!!kind && !featured.includes(kind)) || (found.data ?? []).some((s) => usingFound && kindId === s.endpoint);
  // Under Something else, three lines, each opening its own short list: another service (a key, or an address), an app or
  // program (including one given by its command), and one verified to run on this computer (a server found or started here).
  // Only an option verified to run on this computer sits under the line that says nothing leaves it; a program or app, whose
  // model may run elsewhere, sits under its own line, and anything reached over a network under the services.
  const onThisComputerOnly = (k: Kind) => k.data_path === "local" && takesAddress(k);
  const programs = [...apps, ...more.filter((k) => !takesAddress(k))];
  const onThisComputer = more.filter(onThisComputerOnly);
  const elseGroups = [
    { id: "service", kinds: [...restServices, ...more.filter((k) => takesAddress(k) && !onThisComputerOnly(k))] },
    { id: "app", kinds: programs },
    { id: "computer", kinds: onThisComputer },
  ].filter((g) => g.kinds.length > 0 || (g.id === "computer" && (found.data ?? []).length > 0));
  const chosenGroup = usingFound ? "computer" : (elseGroups.find((g) => !!kind && g.kinds.includes(kind))?.id ?? null);
  const shownGroup = openGroup === null ? chosenGroup : openGroup || null;

  const spend = useSpendLine(guide);
  const hasSlot = useHasContinueSlot();
  // On the step itself Continue saves the account; the drawer that adds another one has its own button.
  const byContinue = guide && hasSlot;
  const chooseWorkData = (answer: WorkData) => {
    setWorkData(answer);
    setLevels(answer === "allow" ? LEVELS.filter((l) => ALLOWED.includes(l) || levels.includes(l)) : ["open"]);
  };

  /** What is still missing to add the account being set up, in words; nothing when it could be added. */
  const incomplete = (() => {
    if (!guide) return "";
    if (!kind) return props.done || (accounts.data ?? []).length > 0 ? "" : t("welcome.ai.why.kind");
    if (added) return "";
    if (builtin && kind.installed === false) return t("welcome.ai.why.app");
    if (kind.local && !usingFound && verdict.state === "idle") return t("welcome.ai.why.local");
    if (!keyReady) return t("welcome.ai.why.key");
    if (asksAddress(kind) && address.trim() === "") return t("welcome.ai.why.address");
    if (generic && command.trim() === "") return t("welcome.advanced.why_command");
    if (verdict.state === "checking") return t(kind.needs_key ? "welcome.ai.why.checking" : "welcome.ai.why.checking_plain");
    if (verdict.state === "failed") return t("welcome.ai.why.failed");
    if (verdict.state === "idle" && (manualModel || (!builtin && list.length === 0 && asked)) && everyday.trim() === "") return t("welcome.ai.why.model");
    if (verdict.state === "idle" && list.length > 0 && everyday.trim() === "") return t("welcome.ai.why.pick_model");
    if (verdict.state === "idle") return t("welcome.ai.why.not_checked");
    if (workData === null) return t("welcome.ai.why.allow");
    if (!ready) return t(signedOut ? "error.signed_out" : "welcome.ai.why.not_ready");
    return "";
  })();
  // A step that is done already has its account: a service chosen to add one more, with nothing filled in yet, never takes
  // Continue away. Once anything is filled in or its check is under way, Continue is held with the form's own reason, so a
  // pasted key is never dropped without a word; "Choose a different service", or emptying the box, lets it go.
  const begun = typed || address.trim() !== (kind?.base_url ?? "") || command.trim() !== "" || (manualModel && !builtin && everyday.trim() !== "") || verdict.state === "checking" || verdict.state === "works";
  const another = !!props.done && !!kind && !added && incomplete !== "" && !begun;
  /** Why Continue can't be pressed yet, in words; nothing when it can. */
  const missing = another ? "" : incomplete;
  const spendWhy = guide && spend.bad ? t("welcome.spend.bad") : "";

  /** Continue: saves the account, tests it, and saves the spending when it was changed. Stays put, saying why, when any of it
   * didn't work. */
  const carryOn = async (): Promise<boolean> => {
    if (kind && !another) {
      const worked = added
        ? (() => test().then((tried) => !!tried && tried.length > 0 && tried.every((r) => r.ok)))()
        : await add();
      if (!(await worked)) return false;
    }
    if (spend.pending && !(await spend.save())) return false;
    if (kind) {
      setKindId("");
      setAdded(null);
      setVerdict({ state: "idle" });
      setWorkData(null);
    }
    return true;
  };
  useContinue(guide ? { run: carryOn, disabled: !!(missing || spendWhy), why: missing || spendWhy, untouched: !kindId && !spend.pending && !spend.bad } : null);

  // The kinds under Something else are a group of their own: one group holding both would have two radios checked at once.
  // For someone with no key yet: the services the catalog says cost nothing, and one that runs here only where the app does.
  const freeWays = guide ? all.filter((k) => !!k.free_way && (props.local || !k.local)) : [];
  const underElse = (e: Kind) => kindChoice(e, gated ? "ai-kind-else" : "ai-kind");
  const kindChoice = (e: Kind, group = "ai-kind") => (
    <RadioCard
      key={e.id}
      name={group}
      value={e.id}
      checked={kindId === e.id && !usingFound}
      onChange={() => choose(e.id)}
      tag={e.recommended && guide ? <Pill>{t("welcome.ai.recommended")}</Pill> : undefined}
      title={e.name}
      description={e.summary || e.note}
      detailsLabel={t("welcome.ai.details")}
      details={
        <>
          <span className="block" data-data-path={e.data_path}>
            {dataPathText(e.data_path, e.data_path_detail, e.data_path_host, t)}
          </span>
          <span className="block">{t("welcome.spend.flat")}</span>
        </>
      }
    />
  );

  /** The servers found running on this computer, each with the button that uses it. */
  const foundCards = (found.data ?? []).map((s) => {
    const chosen = usingFound && kindId === s.endpoint;
    return (
      <div key={s.endpoint} className="found-local" data-chosen={chosen ? "true" : undefined}>
        <p id={`ai-found-${s.endpoint}`}>
          {s.models.length > 0 ? tn("welcome.ai.local_found", s.models.length, { name: s.name }) : t("welcome.ai.local_found_none", { name: s.name })}
        </p>
        <p className="hint" data-data-path="local">
          {t("welcome.ai.path.local")}
        </p>
        <div className="inline-field">
          <Button variant="primary" aria-pressed={chosen} aria-describedby={`ai-found-${s.endpoint}`} onClick={() => chooseFound(s.endpoint)}>
            {t("welcome.ai.local_use")}
          </Button>
          {chosen && (
            <Pill tone="neutral" className="pill-gap">
              <Icon name="check" size={14} />{" "}
              {t("welcome.ai.chosen")}
            </Pill>
          )}
        </div>
      </div>
    );
  });

  const keyDomain = kind?.key_url ? domainOf(kind.key_url) : null;

  /** What a model costs and how much it takes in, in the words the sheet gives. */
  const modelNote = (id: string) => {
    const info = list.find((m) => m.id === id);
    if (!info) return "";
    const parts: string[] = [];
    if (info.context_tokens) parts.push(t("welcome.ai.model_context", { n: info.context_tokens.toLocaleString("en-US") }));
    const read = info.input_per_million;
    const write = info.output_per_million;
    if (read != null && write != null) parts.push(t("welcome.ai.model_price_both", { read: money(read), write: money(write) }));
    else if (read != null) parts.push(t("welcome.ai.model_price_read", { read: money(read) }));
    else if (write != null) parts.push(t("welcome.ai.model_price_write", { write: money(write) }));
    return parts.join(" ");
  };

  /** Choosing a model starts the check with it, since the check is of the model that will do the work. While the key or the address
   * is still missing the check waits for it. */
  const pickModel = (setter: (v: string) => void, which: "everyday" | "harder") => (value: string) => {
    setter(value);
    setOwnPick(true);
    if (guide && kind) void verify(kind, which === "everyday" ? { everyday: value } : { everyday, harder: value });
  };

  const modelSelect = (props2: { id: string; label: string; value: string; onChange: (v: string) => void; same?: boolean }) => (
    <ModelSelect
      id={props2.id}
      label={props2.label}
      value={props2.value}
      onChange={props2.onChange}
      models={shown}
      keep={[props2.value]}
      pickLabel={t("welcome.ai.model_pick")}
      sameLabel={props2.same ? t("welcome.ai.model_same") : undefined}
      note={props2.value === HARDER_SAME ? "" : modelNote(props2.value)}
    />
  );

  /** The models the service lists, to choose from: the app's suggestion is already chosen, when it has one. The search only
   * narrows what is listed; it never chooses, and a model already chosen stays chosen and listed. */
  const modelFields = (
    <>
      {list.length > SEARCH_ABOVE && (
        <FormBlock>
          <SearchField id="ai-model-find" label={t("welcome.ai.model_find")} value={filter} onChange={setFilter} />
          {noMatch && (
            <p className="hint" role="status">
              {t("welcome.ai.model_none")}
            </p>
          )}
        </FormBlock>
      )}
      {!noMatch && modelSelect({ id: "ai-model", label: t("welcome.ai.model_everyday"), value: everyday, onChange: pickModel(setEveryday, "everyday") })}
      {!noMatch &&
        modelSelect({ id: "ai-model-harder", label: t("welcome.ai.model_harder"), value: harder, onChange: pickModel(setHarder, "harder"), same: true })}
    </>
  );

  /** The price of each model that has none anywhere: what it costs to read and to write, per million text units. */
  const priceFields = unpriced.length > 0 && (
    <FormBlock>
      <p className="hint">{t("welcome.ai.price.unknown", { app: t("app.name") })}</p>
      <label className="check-line">
        <input type="checkbox" checked={flat} onChange={(e) => setFlat(e.target.checked)} />
        <span>{t("welcome.ai.price.flat")}</span>
      </label>
      {!flat && unpriced.map((m) => (
        <div key={m.id} className="price-fields" data-price-fields="" role="group" aria-labelledby={`ai-price-title-${m.short}`}>
          <p id={`ai-price-title-${m.short}`} className="field-group-title">
            {t("welcome.ai.price.title", { model: m.id })}
          </p>
          <p className="hint">{t("welcome.ai.price.why", { app: t("app.name") })}</p>
          <FormField id={`ai-price-read-${m.short}`} label={t("welcome.ai.price.read")}>
            <input
              id={`ai-price-read-${m.short}`}
              type="text"
              inputMode="decimal"
              autoComplete="off"
              value={priceOf(m.id).read}
              onChange={(e) => setPrices((cur) => ({ ...cur, [m.id]: { ...priceOf(m.id), read: e.target.value } }))}
            />
          </FormField>
          <FormField id={`ai-price-write-${m.short}`} label={t("welcome.ai.price.write")}>
            <input
              id={`ai-price-write-${m.short}`}
              type="text"
              inputMode="decimal"
              autoComplete="off"
              value={priceOf(m.id).write}
              onChange={(e) => setPrices((cur) => ({ ...cur, [m.id]: { ...priceOf(m.id), write: e.target.value } }))}
            />
          </FormField>
          <p className="hint">{t("welcome.ai.price.hint")}</p>
        </div>
      ))}
    </FormBlock>
  );

  /** The three levels of what an account may see: how the drawer asks, and what Advanced holds in the guide. */
  const levelFields = (
    <CheckboxGroup legend={t("welcome.ai.data")}>
      <div className="choice-row level-list">
        {LEVELS.map((level) => (
          <div key={level} className="level">
            <label className="check-line">
              <input
                type="checkbox"
                checked={levels.includes(level)}
                aria-describedby={`ai-level-${level}`}
                onChange={(e) => setLevels(e.target.checked ? [...levels, level] : levels.filter((l) => l !== level))}
              />
              <span>{t(`welcome.ai.data.${level}`)}</span>
            </label>
            <p className="hint level-hint" id={`ai-level-${level}`}>
              {t(`welcome.ai.data.${level}_hint`)}
            </p>
          </div>
        ))}
      </div>
      <p className="hint">{t("welcome.ai.data_hint")}</p>
      {levels.some((level) => level !== "open") && (
        <p className="hint" role="status" data-level-warning="">
          {t("welcome.ai.data_warn")}
        </p>
      )}
      <p className="hint" data-internal-note="">
        {t("welcome.ai.data_internal_note")}
      </p>
    </CheckboxGroup>
  );

  /** How the check of a new account stands, as a line: checking (a spinner and a word), accepted (a check, the account's label and
   * "Works"), rejected (the reason the check gave, with a mark), or nothing yet. Never by color alone: each has its mark and words. */
  const verdictLine = (
    <div role="status" aria-live="polite" className="verdict">
      {verdict.state === "checking" && (
        <p className="key-state" data-key-state="checking">
          <span className="key-spinner" aria-hidden="true" />
          <span>{t(kind?.needs_key ? "welcome.ai.checking_key" : "welcome.ai.checking_plain")}</span>
        </p>
      )}
      {verdict.state === "works" && (
        <p className="check-ok key-state" data-works="" data-key-state="accepted">
          <Icon name="check" size={14} />
          {kind && <span className="key-label">{kind.name}</span>}
          <span>{t("welcome.ai.works")}</span>
        </p>
      )}
      {verdict.state === "works" && verdict.note && (
        <p className="hint" data-program-note="">{verdict.note}</p>
      )}
      {verdict.state === "failed" && (
        <p className="problem-note key-state" role="alert" data-key-state="rejected">
          <Icon name="alert" size={14} />
          <span>{verdict.message}</span>
          {!verdict.retired?.next && kind && (
            <>
              {" "}
              <Button onClick={() => void verify(kind)}>{t("welcome.ai.check_again")}</Button>
            </>
          )}
          {verdict.retired?.next && kind && (
            <>
              {" "}
              <Button
                onClick={() => {
                  const next = verdict.retired?.next ?? "";
                  setEveryday(next);
                  setOwnPick(false);
                  void verify(kind, { everyday: next, model: next });
                }}
              >
                {t("welcome.ai.retired_use_next")}
              </Button>
            </>
          )}
        </p>
      )}
      {kind && !kind.local && (verdict.state === "works" || verdict.state === "failed") && (
        <p className="hint" data-check-cost="">
          {checkUsd != null ? t("welcome.ai.check_cost_amount", { amount: checkCost(checkUsd) }) : t("welcome.ai.check_cost")}
          {!added && <> {t(byContinue ? "welcome.ai.not_saved_yet.continue" : "welcome.ai.not_saved_yet")}</>}
        </p>
      )}
    </div>
  );

  /** The service's numbered steps: make an account, add credit, make a key and copy it, paste it. */
  const link = (url: string | null | undefined, label: string) => {
    const domain = url ? domainOf(url) : null;
    return url && domain ? (
      <ButtonLink
        variant="quiet"
        size="sm"
        href={url}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={`${label} ${t("welcome.ai.step.opens", { domain })}`}
      >
        {label} <Icon name="external" size={14} />
      </ButtonLink>
    ) : null;
  };
  const step = (n: number, title: string, hint: string, action?: ReactNode, body?: ReactNode) => (
    <li className="numbered-step" key={n}>
      <span className="step-number" aria-hidden="true">
        {n}
      </span>
      <div className="step-text">
        <strong>{title}</strong>
        <span className="hint block">{hint}</span>
        {body}
      </div>
      {action && <div className="step-action">{action}</div>}
    </li>
  );
  const credit = spend.perDay != null && spend.perDay > 0 ? amount(Math.round(spend.perDay * 5)) : null;

  /** Where the key is pasted, or (on a hosted app) where it is kept; the check runs when it is pasted. */
  const keyField = !kind ? null : props.local ? (
    <FormField id="ai-key" label={t("welcome.ai.key")}>
      <div className="inline-field">
        <input
          id="ai-key"
          type={showKey ? "text" : "password"}
          value={key}
          autoComplete="off"
          spellCheck={false}
          disabled={keyRef.trim() !== ""}
          aria-describedby="ai-key-hint"
          aria-invalid={(verdict.state === "failed" && verdict.keyAtFault) || (listProblem && listKeyAtFault) ? true : undefined}
          data-key-field-state={verdict.state}
          onKeyDown={enterChecks}
          onBlur={(e) => {
            // Leaving the box checks only a key that changed since the last check: a click on the model list after a paste
            // must not start a second check that replaces the list under the click.
            const typed = e.target.value.trim();
            if (guide && typed !== "" && typed !== verifiedKey.current && verdict.state === "idle") void verify(kind, { key: e.target.value });
          }}
          onChange={(e) => {
            setKey(e.target.value);
            if (guide && e.target.value.trim() !== verifiedKey.current) {
              verifying.current += 1;
              setVerdict({ state: "idle" });
            }
          }}
          onPaste={(e) => {
            // A key pasted into an empty field is checked at once; typing waits until the cursor leaves the box.
            const pasted = e.clipboardData.getData("text").trim();
            if (key !== "" || !pasted) return;
            if (guide) void verify(kind, { key: pasted });
            else if (canList && (!asksAddress(kind) || address.trim() !== "")) void check(kind, { key: pasted });
          }}
        />
        <Button size="sm" aria-controls="ai-key" onClick={() => setShowKey((v) => !v)}>
          {t(showKey ? "welcome.ai.key_hide" : "welcome.ai.key_show")}
        </Button>
      </div>
      <p className="hint" id="ai-key-hint">
        {t(byContinue ? "welcome.ai.key_hint.continue" : "welcome.ai.key_hint")} {!kind.needs_key && t("welcome.ai.key_optional")}
      </p>
    </FormField>
  ) : (
    <FormField id="ai-key-where" label={t("welcome.ai.key_where")}>
      <input
        id="ai-key-where"
        type="text"
        value={keyRef}
        autoComplete="off"
        aria-describedby="ai-key-where-hint"
        onKeyDown={enterChecks}
        onBlur={(e) => {
          const typed = e.target.value.trim();
          if (guide && typed !== "" && typed !== verifiedWhere.current && verdict.state === "idle") void verify(kind);
        }}
        onChange={(e) => {
          setKeyRef(e.target.value);
          if (guide) {
            verifying.current += 1;
            setVerdict({ state: "idle" });
          }
        }}
      />
      <p className="hint" id="ai-key-where-hint">
        {t("welcome.ai.key_where_hint")}
      </p>
    </FormField>
  );

  // With an account the step reads as done: the accounts lead, one row each, then the way to add another, then the spending limits.
  if (guide && (accounts.data ?? []).length > 0 && !kind && !added) {
    const closeAdd = () => {
      setAdding(false);
      setAddDirty(false);
      restoreFocus(() => addButton.current);
    };
    return (
      <div className="guide-body" data-ai-accounts-lead="">
        <AiAccounts local={props.local} level={3} compact />
        <Actions>
          <Button ref={addButton} variant="secondary" size="sm" icon="plus" aria-haspopup="dialog" onClick={() => setAdding(true)}>
            {t("walkthrough.ai.add_another")}
          </Button>
        </Actions>
        {spend.node}
        <div className="guide-test">
          <div role="status" aria-live="polite">
            {testing && <p className="hint">{t("welcome.ai.testing")}</p>}
            {testProblem && <p className="problem-note">{testProblem}</p>}
          </div>
        </div>
        <Drawer open={adding} title={t("ai_add.title")} dirty={addDirty} wide onClose={closeAdd}>
          {adding && <WelcomeAi local={props.local} done drawer={{ onAdded: closeAdd, onCancel: closeAdd, onDirty: setAddDirty }} />}
        </Drawer>
      </div>
    );
  }

  return (
    <div className="guide-body">
      {restoredDraft && (
        <p className="hint" role="status" data-draft-restored="">
          {t("draft.restored")}
        </p>
      )}
      {endpoints.isPending ? (
        <Skeleton />
      ) : endpoints.isError || !endpoints.data?.length ? (
        <EmptyState text={t("welcome.ai.no_kinds")} />
      ) : (
        <form
          onSubmit={(e) => {
            // Enter in a field never adds the account: only the Add button does.
            e.preventDefault();
          }}
        >
          {kind && (
            <div className="chosen-service" data-chosen-service="">
              <h3 className="chosen-service-name" ref={chosenHeading} tabIndex={-1}>
                {kind.name}
              </h3>
              <Button variant="quiet" size="sm" onClick={backToList}>
                {t("welcome.ai.change_service")}
              </Button>
            </div>
          )}
          {!kind && freeWays.length > 0 && (
            <div className="free-ways" role="group" aria-labelledby="ai-free-title" data-free-ways="">
              <h3 id="ai-free-title">{tn("welcome.ai.free", freeWays.length)}</h3>
              <div className="free-way-list">
                {freeWays.map((k) => (
                  // A server found running here is used as it is; the rest open their own steps.
                  <button key={k.id} type="button" className="else-line" onClick={() => (foundIds.has(k.id) ? chooseFound(k.id) : choose(k.id))}>
                    <span>
                      <strong>{k.name}</strong>
                      <span className="hint block">{k.free_way}</span>
                    </span>
                    <Icon name="chevron" size={16} />
                  </button>
                ))}
              </div>
            </div>
          )}
          {!kind && (
          // In Settings one plain line says how to choose among the services; setup's step has its own words for it.
          <CheckboxGroup legend={t("welcome.ai.kind")} hint={drawer ? t("ai_add.kind_hint") : undefined}>
            {gated && (
              <RadioCards ref={firstKind} className="cards-three" arrowsMove>
                {featured.map((e) => kindChoice(e))}
                <RadioCard name="ai-kind" value="" checked={elseShown} onChange={chooseSomethingElse} title={t("welcome.ai.else")} description={t("welcome.ai.else_note")} />
              </RadioCards>
            )}
            {elseShown && gated && (
              <div className="else-list">
                <p className="hint" data-technical-note="">
                  <Icon name="help" size={14} /> <strong>{t("welcome.ai.else_technical_label")}</strong> {t("welcome.ai.else_technical")}
                </p>
                {elseGroups.map((g) => (
                  <div key={g.id} className="else-group" data-group={g.id}>
                    <button
                      type="button"
                      className="else-line"
                      aria-expanded={shownGroup === g.id}
                      aria-controls={`ai-else-${g.id}`}
                      onClick={() => setOpenGroup(shownGroup === g.id ? "" : g.id)}
                    >
                      <span>
                        <strong>{t(`welcome.ai.else.${g.id}`)}</strong>
                        <span className="hint block">{t(`welcome.ai.else.${g.id}_note`)}</span>
                      </span>
                      <Icon name={shownGroup === g.id ? "chevron-down" : "chevron"} size={16} />
                    </button>
                    {shownGroup === g.id && (
                      <div id={`ai-else-${g.id}`} className="else-body">
                        {g.id === "computer" && foundCards}
                        {g.kinds.length > 0 && <RadioCards arrowsMove>{g.kinds.map(underElse)}</RadioCards>}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
            {elseShown && !gated && (
              <div>
                {foundCards}
                {services.length > 0 && (
                  <RadioCards ref={firstKind} arrowsMove>
                    {services.map(underElse)}
                  </RadioCards>
                )}
                {apps.length > 0 && (
                  <FormBlock className="ai-apps-group" role="group" aria-labelledby="ai-apps-title">
                    <h3 id="ai-apps-title">{t("welcome.ai.apps")}</h3>
                    <RadioCards arrowsMove>{apps.map(underElse)}</RadioCards>
                  </FormBlock>
                )}
                {more.length > 0 && (
                  <details
                    className="more-options"
                    open={moreOpen}
                    onToggle={(e) => setMoreOpen((e.currentTarget as HTMLDetailsElement).open)}
                  >
                    <summary>{t("welcome.ai.more")}</summary>
                    <RadioCards arrowsMove>{more.map(underElse)}</RadioCards>
                  </details>
                )}
              </div>
            )}
          </CheckboxGroup>
          )}
          {kind && (
            <>
              {kind.note && (
                <p className="hint" data-kind-note="">
                  {kind.note}
                </p>
              )}
              {kind && asksAddress(kind) && (
                <FormField id="ai-address" label={t("welcome.ai.address")}>
                  <input
                    id="ai-address"
                    type="text"
                    value={address}
                    autoComplete="off"
                    aria-describedby="ai-address-hint"
                    onKeyDown={enterChecks}
                    onChange={(e) => {
                      setAddress(e.target.value);
                      if (guide) {
                        verifying.current += 1;
                        setVerdict({ state: "idle" });
                      }
                    }}
                    onBlur={(e) => {
                      if (guide && e.target.value.trim() !== "" && verdict.state === "idle") void verify(kind, { address: e.target.value });
                    }}
                  />
                  <p className="hint" id="ai-address-hint">
                    {t(guide ? "welcome.ai.address_hint_guide" : "welcome.ai.address_hint")}
                  </p>
                </FormField>
              )}
              {kind && asksAddress(kind) && address.trim() !== "" && unprotectedAsked === address.trim() && (
                <label className="check-line">
                  <input
                    type="checkbox"
                    checked={unprotectedTaken === address.trim()}
                    onChange={(e) => {
                      const accepted = e.target.checked ? address.trim() : "";
                      setUnprotectedTaken(accepted);
                      setProblem("");
                      if (guide) void verify(kind, { accepted });
                      else if (accepted && canList) void check(kind, { accepted });
                    }}
                  />{" "}
                  {t("welcome.ai.accept_unencrypted")}
                </label>
              )}
              {builtin && kind.installed != null && (
                <div className="check-row">
                  <p className="hint" id="ai-app-status" role="status">
                    <Icon name={kind.installed ? "check" : "close"} size={14} />{" "}
                    {endpoints.isFetching ? t("welcome.ai.app_checking") : t(kind.installed ? "welcome.ai.app_installed" : "welcome.ai.app_missing", { app: kind.name })}
                  </p>
                  <Button
                    disabled={endpoints.isFetching}
                    aria-describedby="ai-app-status"
                    onClick={() =>
                      void (() => {
                        lookAgain.current = true;
                        return endpoints.refetch();
                      })().then((again) => {
                        const now = again.data?.find((e) => e.id === kind.id);
                        if (guide && now?.installed) checkProgram(now);
                      })
                    }
                  >
                    {t("welcome.ai.check")}
                  </Button>
                </div>
              )}
              {kind.local && !usingFound && (
                <div className="check-row" data-local-start="">
                  <p className="hint" id="ai-local-status">
                    {t("welcome.ai.local_start")}
                  </p>
                  <Button
                    disabled={guide ? verdict.state === "checking" : !canCheck}
                    aria-describedby="ai-local-status"
                    onClick={() => void (guide ? verify(kind, { model: "" }) : check(kind))}
                  >
                    {t("welcome.ai.check")}
                  </Button>
                  {link(kind.install_url, t("welcome.ai.local_get"))}
                </div>
              )}
              {generic && (
                <>
                  <FormField id="ai-command" label={t("welcome.advanced.command")}>
                    <input
                      id="ai-command"
                      type="text"
                      value={command}
                      autoComplete="off"
                      aria-describedby="ai-command-hint"
                      onChange={(e) => {
                        setCommand(e.target.value);
                        if (guide) {
                          verifying.current += 1;
                          setVerdict({ state: "idle" });
                        }
                      }}
                      onBlur={(e) => {
                        if (guide && e.target.value.trim() !== "" && verdict.state === "idle") void verify(kind, { command: e.target.value });
                      }}
                    />
                    <p className="hint" id="ai-command-hint">
                      {/* The person types this mark into the box as it is written. */}
                      {t("welcome.advanced.command_hint", { model: "{model}" })}
                    </p>
                  </FormField>
                  <CheckboxGroup legend={t("welcome.ai.packet_via")}>
                    <div className="choice-row">
                      {(["stdin", "file"] as const).map((v) => (
                        <label key={v} className="check-line">
                          <input
                            type="radio"
                            name="ai-packet-via"
                            checked={packetVia === v}
                            onChange={() => {
                              setPacketVia(v);
                              if (guide && verdict.state !== "idle") void verify(kind, { packetVia: v });
                            }}
                          />
                          <span>{t(`welcome.ai.packet_via.${v}`)}</span>
                        </label>
                      ))}
                    </div>
                  </CheckboxGroup>
                  <CheckboxGroup legend={t("welcome.ai.output_via")}>
                    <div className="choice-row">
                      {(["stdout", "outbox"] as const).map((v) => (
                        <label key={v} className="check-line">
                          <input
                            type="radio"
                            name="ai-output-via"
                            checked={outputVia === v}
                            onChange={() => {
                              setOutputVia(v);
                              if (guide && verdict.state !== "idle") void verify(kind, { outputVia: v });
                            }}
                          />
                          <span>{t(`welcome.ai.output_via.${v}`)}</span>
                        </label>
                      ))}
                    </div>
                  </CheckboxGroup>
                </>
              )}
              {hasKeyField && (
                <section className="key-step" aria-labelledby="ai-key-steps">
                  {guide && kind.needs_key ? (
                    <>
                      <h3 id="ai-key-steps">{t("welcome.ai.steps_title", { name: kind.name })}</h3>
                      <ol className="plain-list numbered-steps">
                        {step(
                          1,
                          t("welcome.ai.step.account"),
                          t("welcome.ai.step.account_hint", { name: kind.name }),
                          link(kind.signup_url, t("welcome.ai.step.open_signup")),
                        )}
                        {step(
                          2,
                          t("welcome.ai.step.credit"),
                          credit ? t("welcome.ai.step.credit_hint", { amount: credit, day: amount(spend.perDay ?? 0) }) : t("welcome.ai.step.credit_hint_plain"),
                          link(kind.credit_url, t("welcome.ai.step.open_billing")),
                        )}
                        {step(3, t("welcome.ai.step.key"), t("welcome.ai.step.key_hint"), link(kind.key_url, t("welcome.ai.step.open_keys")))}
                        {step(
                          4,
                          t(props.local ? "welcome.ai.step.paste" : "welcome.ai.step.paste_hosted"),
                          t(props.local ? "welcome.ai.step.paste_hint" : "welcome.ai.key_where_hint"),
                          undefined,
                          keyField,
                        )}
                      </ol>
                    </>
                  ) : (
                    <>
                      {kind.needs_key && (
                        <>
                          <h4 id="ai-key-steps">{t("welcome.ai.key_steps")}</h4>
                          <ol className="plain-list key-steps">
                            <li>
                              {keyDomain ? (
                                <a href={kind.key_url} target="_blank" rel="noopener noreferrer">
                                  {t("welcome.ai.key_open", { domain: keyDomain })}
                                </a>
                              ) : (
                                t("welcome.ai.key_make")
                              )}
                            </li>
                            <li>{t(props.local ? "welcome.ai.key_paste" : "welcome.ai.key_paste_hosted")}</li>
                          </ol>
                        </>
                      )}
                      {keyField}
                    </>
                  )}
                </section>
              )}
              {guide && verdictLine}
              {/* In the drawer the button at its foot checks the key; how the check went is said here, under the key. */}
              {canList && !guide && (
                <div role="status" aria-live="polite">
                  {listing && <p className="hint">{t("welcome.ai.checking")}</p>}
                  {listProblem && (
                    <p className="problem-note" role="alert">
                      {listProblem}
                    </p>
                  )}
                </div>
              )}
              {showModels && (
                <>
                  {manualModel ? (
                    <FormField id="ai-model" label={t("welcome.ai.model")}>
                      <input
                        id="ai-model"
                        type="text"
                        value={everyday}
                        autoComplete="off"
                        aria-describedby="ai-model-hint"
                        onChange={(e) => {
                          setEveryday(e.target.value);
                          if (guide) {
                            verifying.current += 1;
                            setVerdict({ state: "idle" });
                          }
                        }}
                        onBlur={(e) => {
                          if (guide && e.target.value.trim() !== "" && verdict.state === "idle") void verify(kind, { everyday: e.target.value });
                        }}
                      />
                      <p className="hint" id="ai-model-hint">
                        {t(agent ? "welcome.ai.model_agent_hint" : "welcome.ai.model_hint")}
                      </p>
                    </FormField>
                  ) : builtin && optional && examples.length === 0 ? (
                    // The program's command names no model, so a name typed here would never reach it.
                    <p className="hint">{t("welcome.ai.model_program_picks_hint")}</p>
                  ) : builtin ? (
                    <>
                      <FormField id="ai-model" label={t("welcome.ai.model_choice")}>
                        <Select
                          id="ai-model"
                          value={customModel ? OTHER_MODEL : everyday}
                          onChange={(e) => {
                            const other = e.target.value === OTHER_MODEL;
                            setCustomModel(other);
                            setEveryday(other ? "" : e.target.value);
                            if (guide && !other) void verify(kind, { everyday: e.target.value, model: e.target.value });
                          }}
                        >
                          {optional && <option value="">{t("welcome.ai.model_program_picks")}</option>}
                          {examples.map((m) => (
                            <option key={m} value={m}>
                              {roleLabel(m)}
                            </option>
                          ))}
                          <option value={OTHER_MODEL}>{t("welcome.ai.model_other")}</option>
                        </Select>
                      </FormField>
                      {examples.length > 1 && (
                        <FormField id="ai-model-harder" label={t("welcome.ai.model_harder")}>
                          <Select id="ai-model-harder" value={harder} onChange={(e) => pickModel(setHarder, "harder")(e.target.value)}>
                            <option value={HARDER_SAME}>{t("welcome.ai.model_same")}</option>
                            {examples.map((m) => (
                              <option key={m} value={m}>
                                {roleLabel(m)}
                              </option>
                            ))}
                          </Select>
                          <p className="hint">{t("welcome.ai.model_harder_hint")}</p>
                        </FormField>
                      )}
                      {customModel && (
                        <FormField id="ai-model-custom" label={t("welcome.ai.model")}>
                          <input
                            id="ai-model-custom"
                            type="text"
                            value={everyday}
                            autoComplete="off"
                            aria-describedby="ai-model-custom-hint"
                            onChange={(e) => {
                              setEveryday(e.target.value);
                              if (guide) {
                                verifying.current += 1;
                                setVerdict({ state: "idle" });
                              }
                            }}
                            onBlur={(e) => {
                              if (guide && e.target.value.trim() !== "" && verdict.state === "idle") void verify(kind, { everyday: e.target.value });
                            }}
                          />
                          <p className="hint" id="ai-model-custom-hint">
                            {t("welcome.ai.model_agent_hint")}
                          </p>
                        </FormField>
                      )}
                    </>
                  ) : guide && ((everyday !== "" && !ownPick) || list.length === 0) ? (
                    // The app's suggestion is used without showing a model's name; with none, the person picks below, and what they
                    // picked stays there to change.
                    list.length > 0 && <p className="hint">{t("welcome.ai.model_auto")}</p>
                  ) : guide ? (
                    modelFields
                  ) : (
                    list.length > 0 && (
                      // The suggested model is already chosen; the choice is one line until the person asks to change it, and
                      // open while nothing is chosen.
                      <details
                        className="more-options model-details"
                        open={modelsOpen || noMatch || everyday === ""}
                        onToggle={(e) => setModelsOpen((e.currentTarget as HTMLDetailsElement).open)}
                      >
                        <summary>{t("welcome.ai.models_summary")}</summary>
                        {modelFields}
                      </details>
                    )
                  )}
                  {priceFields}
                  {agent && <AgentBilling id="ai-agent-billing" value={agentFlat} onChange={setAgentFlat} />}
                </>
              )}
              {guide && verdict.state === "works" && (
                <CheckboxGroup legend={t("welcome.ai.allow.title")} hint={t("welcome.ai.allow.private")} className="allow-question" data-allow-question="">
                  <RadioCards>
                  {(["allow", "not_now"] as const).map((answer) => (
                    <RadioCard key={answer} name="ai-work-data" value={answer} checked={workData === answer} onChange={() => chooseWorkData(answer)} title={<>{t(`welcome.ai.allow.${answer}`)}</>} description={<>{t(`welcome.ai.allow.${answer}_note`)}</>} mark />
                  ))}
                  </RadioCards>
                  {/* Which account it is, and what the app can't tell, are one fold away, after the answers: the question stays short. */}
                  <details className="more-options" data-allow-account="">
                    <summary>{t("welcome.ai.allow.more")}</summary>
                    <p className="hint">
                      {verdict.identity
                        ? t("welcome.ai.allow.account", { service: kind.name, identity: verdict.identity })
                        : t("welcome.ai.allow.account_unknown", { service: kind.name })}
                    </p>
                    {!verdict.identity && verdict.unknown && isBuiltin(kind) && <p className="hint" data-allow-unknown="">{t("welcome.ai.allow.unknown")}</p>}
                  </details>
                </CheckboxGroup>
              )}
              {!guide && levelFields}
              {drawer ? (
                <>
                  <FormField id="ai-label" label={t("ai_add.name")}>
                    <input
                      id="ai-label"
                      type="text"
                      value={shownLabel}
                      autoComplete="off"
                      aria-describedby="ai-label-hint"
                      onChange={(e) => {
                        setLabelText(e.target.value);
                        setLabelTouched(true);
                      }}
                    />
                    <p className="hint" id="ai-label-hint">
                      {t("ai_add.name_hint")}
                    </p>
                  </FormField>
                  <CheckboxGroup legend={t("ai_add.for")}>
                    <RadioCards>
                    {(["work", "backup", "none"] as const)
                      .filter((choice) => choice !== "backup" || mains.length > 0)
                      .map((choice) => (
                        <RadioCard key={choice} name="ai-for" value={choice} checked={chosenFor === choice} onChange={() => setForWhat(choice)} title={<>{t(`ai_add.for.${choice}`)}</>} description={<>{choice === "work"
                                ? mains.length
                                  ? t("ai_add.for.work_note", { main: mainName })
                                  : t("ai_add.for.work_note_first")
                                : choice === "backup"
                                  ? checkUsd == null
                                    ? t("ai_add.for.backup_note_free", { main: mainName })
                                    : t("ai_add.for.backup_note", { main: mainName, amount: checkCost(checkUsd) })
                                  : t("ai_add.for.none_note")}</>} />
                      ))}
                    </RadioCards>
                  </CheckboxGroup>
                </>
              ) : null}
              {guide && spend.node}
              <details className="more-options advanced" data-advanced="">
                <summary>{t("welcome.ai.advanced")}</summary>
                {!drawer && (
                  <FormField id="ai-name" label={t("welcome.ai.name")}>
                    <input
                      id="ai-name"
                      type="text"
                      value={shownLabel}
                      autoComplete="off"
                      aria-describedby="ai-name-hint"
                      onChange={(e) => {
                        setLabelText(e.target.value);
                        setLabelTouched(true);
                      }}
                    />
                    <p className="hint" id="ai-name-hint">
                      {t("welcome.ai.name_hint")}
                    </p>
                  </FormField>
                )}
                {!guide && takesAddress(kind) && !asksAddress(kind) && (
                  <FormField id="ai-address-fixed" label={t("welcome.ai.address")}>
                    <input id="ai-address-fixed" type="text" value={kind.base_url} readOnly />
                  </FormField>
                )}
                {!guide && !agent && (props.local || !hasKeyField) && (
                  <FormField id="ai-key-ref" label={t("welcome.ai.key_ref")}>
                    <input
                      id="ai-key-ref"
                      type="text"
                      value={keyRef}
                      autoComplete="off"
                      disabled={key.trim() !== ""}
                      aria-describedby="ai-key-ref-hint"
                      onKeyDown={enterChecks}
                      onChange={(e) => setKeyRef(e.target.value)}
                    />
                    <p className="hint" id="ai-key-ref-hint">
                      {t(props.local ? "welcome.ai.key_ref_hint" : "welcome.ai.key_where_hint")}
                    </p>
                  </FormField>
                )}
              </details>
              {overLimit && askedGo && checkUsd != null && (
                <p className="hint" role="alert">
                  {t("ai_add.over", { amount: checkCost(checkUsd), limit: money(confirmAbove) })}
                </p>
              )}
              {problem && (
                <p className="problem-note" role="alert">
                  {problem}
                </p>
              )}
              {drawer && (
                // At the drawer's foot and kept in view while the form above it scrolls: one main button that checks the key and adds the account.
                <DialogFooter data-add-foot="">
                  <Button variant="quiet" disabled={busy} onClick={drawer.onCancel}>
                    {t("ai_add.cancel")}
                  </Button>
                  {drawerWhy && (
                    <p className="hint" id="ai-add-why">
                      {drawerWhy}
                    </p>
                  )}
                  <Button variant="primary" disabled={!drawerReady} aria-describedby={drawerWhy ? "ai-add-why" : undefined} onClick={() => void addOrAsk()}>
                    {busy
                      ? t("ai_add.adding")
                      : listing
                        ? t("ai_add.checking")
                      : chosenFor === "none"
                        ? t("ai_add.add")
                        : checkUsd == null
                          ? t("ai_add.add_check")
                          : overLimit && askedGo
                            ? t("ai_add.go_ahead", { amount: checkCost(checkUsd) })
                            : t("ai_add.add_check_cost", { amount: checkCost(checkUsd) })}
                  </Button>
                </DialogFooter>
              )}
            </>
          )}
          {guide && !kind && spend.nodeShort}
          {guide && !hasSlot && (
            <Actions align="end">
              <Button variant="primary" loading={busy || testing} disabled={!!(missing || spendWhy)} reason={missing || spendWhy || undefined} onClick={() => void carryOn()}>
                {t("welcome.ai.save")}
              </Button>
            </Actions>
          )}
        </form>
      )}
      {guide && (
        <>
          {(accounts.data ?? []).length > 0 && <AiAccounts local={props.local} level={3} compact />}
          <div className="guide-test">
            <div role="status" aria-live="polite">
              {testing && <p className="hint">{t("welcome.ai.testing")}</p>}
              {results && rows.length === 0 && <p className="hint">{t("welcome.ai.test_none")}</p>}
              {rows.length > 0 && (
                <ul className="plain-list test-results">
                  {rows.map((r) => (
                    <li key={r.key} className={r.ok ? "result-ok" : "result-bad"}>
                      {r.text}
                      {" "}
                      <Icon name={r.ok ? "check" : "close"} size={14} />
                      {r.note && <span className="hint" data-program-note=""> {r.note}</span>}
                    </li>
                  ))}
                </ul>
              )}
              {testProblem && <p className="problem-note">{testProblem}</p>}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
