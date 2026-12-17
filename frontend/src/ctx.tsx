import { createContext, useContext } from "react";
import { Me, Req } from "./api";

export type Ctx = { me: Me; requests: Req[]; refresh: () => void; notify: (m: string) => void };
export const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);
