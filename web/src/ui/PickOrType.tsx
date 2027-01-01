// A box that offers what is already used and still takes something new (design 7.12): the words are typed as in any box, and the
// arrow at its end opens the list to pick from (the WAI-ARIA editable combobox). Typing keeps only the choices that hold what is
// typed; Down and Up go through them, Enter or a click picks one, and Escape closes the list and keeps the words. What is typed is
// the value whether or not the list has it. A field whose values are a fixed set is a `Select`, never this. With nothing to offer
// it is a plain box with no arrow. Give it an id and a label (FormField), or a name of its own (`aria-label`).
import { useEffect, useId, useRef, useState, type KeyboardEvent, type Ref } from "react";
import { Popover as AriaPopover } from "react-aria-components";
import { useWords } from "../lib/wording";
import { contained } from "./containEvents";
import { Icon } from "./Icon";
import { fold } from "./Select";
import list from "./Select.module.css";
import styles from "./PickOrType.module.css";

export interface PickOrTypeProps {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  /** What is offered, each once, in the order shown. */
  choices: readonly string[];
  autoFocus?: boolean;
  disabled?: boolean;
  "aria-label"?: string;
  "aria-describedby"?: string;
  ref?: Ref<HTMLInputElement>;
}

export function PickOrType(props: PickOrTypeProps) {
  const { value, choices, disabled, ref } = props;
  const { t, tn } = useWords();
  const [open, setOpen] = useState(false);
  // The list keeps to what is typed only while typing: opened by its arrow it shows everything there is.
  const [typing, setTyping] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const [label, setLabel] = useState<string | undefined>(undefined);
  const box = useRef<HTMLInputElement | null>(null);
  const current = useRef<HTMLLIElement | null>(null);
  /** Where the box stood when its list opened. */
  const stood = useRef<number | undefined>(undefined);
  const listId = useId();
  const wanted = fold(value.trim());
  const shown = typing && wanted ? choices.filter((c) => fold(c).includes(wanted)) : choices;
  const showing = open && shown.length > 0 && !disabled;
  const optionId = (c: string) => `${listId}-${choices.indexOf(c)}`;
  useEffect(() => current.current?.scrollIntoView?.({ block: "nearest" }), [active]);

  const setBox = (el: HTMLInputElement | null) => {
    box.current = el;
    if (typeof ref === "function") ref(el);
    else if (ref) ref.current = el;
  };
  const show = (at: string | null = null) => {
    // The list is named as its box is: by its own name, or by the label that points at it.
    setLabel(props["aria-label"] ?? (Array.from(box.current?.labels ?? [])[0]?.textContent?.replace(/\s+/g, " ").trim() || undefined));
    stood.current = box.current?.getBoundingClientRect().top;
    setActive(at);
    setOpen(true);
  };
  const close = () => {
    setOpen(false);
    setTyping(false);
    setActive(null);
  };
  /** The page scrolled under an open list: it closes only when its box moved away. A scroll that had already ended when the box was
   * pressed is told a moment later, and must not take the list away again. */
  const closeIfMoved = () => {
    if (box.current?.getBoundingClientRect().top !== stood.current) close();
  };
  const pick = (choice: string) => {
    props.onChange(choice);
    close();
    box.current?.focus();
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (disabled) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const down = e.key === "ArrowDown";
      if (!showing) {
        setTyping(false);
        show(choices.includes(value) ? value : (down ? choices[0] : choices[choices.length - 1]));
        return;
      }
      const at = active === null ? -1 : shown.indexOf(active);
      setActive(shown[at < 0 ? (down ? 0 : shown.length - 1) : Math.min(shown.length - 1, Math.max(0, at + (down ? 1 : -1)))]);
    } else if (e.key === "Enter" && showing && active !== null && shown.includes(active)) {
      // Enter picks the choice pointed at; with none pointed at, the words typed stand and Enter is the form's.
      e.preventDefault();
      pick(active);
    } else if (e.key === "Escape" && showing) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  };

  const input = (
    <input
      ref={setBox}
      id={props.id}
      type="text"
      autoComplete="off"
      autoFocus={props.autoFocus}
      disabled={disabled}
      aria-label={props["aria-label"]}
      aria-describedby={props["aria-describedby"]}
      value={value}
      {...(choices.length > 0
        ? {
            role: "combobox",
            "aria-autocomplete": "list" as const,
            "aria-expanded": showing,
            "aria-controls": showing ? listId : undefined,
            "aria-activedescendant": showing && active !== null && shown.includes(active) ? optionId(active) : undefined,
            className: styles.input,
            onClick: () => !showing && show(),
            onBlur: close,
            onKeyDown: onKey,
          }
        : {})}
      onChange={(e) => {
        props.onChange(e.target.value);
        if (choices.length === 0) return;
        setTyping(true);
        show();
      }}
    />
  );
  // The box keeps its place whether or not there is anything to offer yet, so choices that come later never take the cursor from it.
  if (choices.length === 0) return <div className={styles.box}>{input}</div>;
  return (
    <div className={styles.box} data-ui="pick-or-type" data-open={showing ? "" : undefined}>
      {input}
      {/* The arrow is the pointer's way to the list; the keyboard's is Down, so it is no stop of its own. */}
      <button type="button" tabIndex={-1} aria-hidden="true" disabled={disabled} className={styles.arrow} onMouseDown={(e) => e.preventDefault()} onClick={() => {
        box.current?.focus();
        if (showing) close();
        else {
          setTyping(false);
          show(choices.includes(value) ? value : null);
        }
      }} />
      <span role="status" className="sr">
        {showing ? tn("pick_or_type.count", shown.length) : ""}
      </span>
      <AriaPopover triggerRef={box} isNonModal isOpen={showing} onOpenChange={(next) => !next && closeIfMoved()} placement="bottom start" offset={4} className={list.popover}>
        <div className={list.panel} {...contained}>
          <ul id={listId} role="listbox" aria-label={label ?? t("pick_or_type.list")} className={list.list}>
            {shown.map((c) => (
              <li
                key={c}
                id={optionId(c)}
                ref={c === active ? current : undefined}
                role="option"
                aria-selected={c === value}
                data-active={c === active ? "" : undefined}
                className={list.option}
                // The press lands before the box loses the cursor, so the list is still there to be clicked.
                onMouseDown={(e) => e.preventDefault()}
                onMouseMove={() => c !== active && setActive(c)}
                onClick={() => pick(c)}
              >
                <span className={list.check}>{c === value && <Icon name="check" size={16} />}</span>
                <span className={list.text}>{c}</span>
              </li>
            ))}
          </ul>
        </div>
      </AriaPopover>
    </div>
  );
}
