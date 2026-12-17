import { createContext, useContext } from "react";
import { Req } from "./api";

export type Ctx = {
  me: { tg_id: number; name: string; deploy_host: string; base_domain: string };
  requests: Req[];
  refresh: () => void;
  notify: (m: string) => void;
  propose: (action: string, params?: Record<string, unknown>, ok?: string) => Promise<void>;
};
export const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);
