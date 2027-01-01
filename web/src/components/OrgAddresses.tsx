// The addresses a company is written to at, under its name in the list and on its page: a long one breaks inside its own place.
import styles from "./OrgAddresses.module.css";

export function OrgAddresses(props: { addresses: string[] }) {
  if (props.addresses.length === 0) return null;
  return (
    <div className={styles.addresses} data-org-address="">
      {props.addresses.join(", ")}
    </div>
  );
}
