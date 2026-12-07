import { createContext, useContext } from 'react';

/**
 * How a plan card starts a plan in the open chat: `runPlan(name)` sends `/execute_plan <name>`. Null where
 * the chat cannot take a message (no provider, or not connected): the card then has no Run button.
 */
export const PlanRunContext = createContext({ runPlan: null });

export const usePlanRun = () => useContext(PlanRunContext);
