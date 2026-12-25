// Signing out of an account, in one place: what is said when it worked, and when it didn't. A sign-out that failed names the account
// and says it is still signed in only when the sign-ins, read again, say so: a refusal may also mean that it was signed out already.
import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api } from "./api";
import { SIGNED_OUT_READS, useAct } from "./act";
import { useWords } from "./wording";

export function useSignOut(): (out: { /** The sign-in's name. */ name: string; /** The service as the person knows it. */ service: string; /** The one account to sign out, by its key; without one, every account of the service. */ key?: string | null; /** The account in the person's words. */ account?: string }) => Promise<void> {
  const { t } = useWords();
  const act = useAct();
  const client = useQueryClient();
  return useCallback(
    async ({ name, service, key, account }) => {
      const label = account ?? service;
      /** Whether it is signed in now: null when that couldn't be read, or when its sign-in is one that has run out. */
      const still = async (): Promise<boolean | null> => {
        try {
          const now = await api.signIns();
          client.setQueryData(["sign-ins"], now);
          const item = now.find((s) => s.name === name);
          const status = key ? (item?.accounts ?? []).find((a) => a.key === key)?.status : item?.status;
          return status === "signed_in" ? true : status === undefined || status === "signed_out" ? false : null;
        } catch {
          return null;
        }
      };
      await act(
        () => (key ? api.signOut(name, key) : api.signOut(name)),
        () => ({ message: account ? t("sign_in.signed_out_account_toast", { account, label: service }) : t("sign_in.signed_out_toast", { label: service }) }),
        undefined,
        {
          ...SIGNED_OUT_READS,
          failure: async () => {
            const signedIn = await still();
            if (signedIn === false) return { message: t("sign_in.already_out", { label }), final: true };
            return { message: t(signedIn ? "sign_in.sign_out_failed" : "sign_in.sign_out_failed_unread", { label }) };
          },
        },
      );
    },
    [act, client, t],
  );
}
