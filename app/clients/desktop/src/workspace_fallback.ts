export interface WorkspaceLayout {
  presetName: string;
  tickers: readonly ["ACME", "NOVA", "GLOB", "VRTX-SIM"];
  readOnly: boolean;
  source: "mongodb-psc" | "local-default-fallback";
  pscCidr: "10.16.200.0/24";
  spannerLayoutBytes: 0;
}

export const DEFAULT_READ_ONLY_LAYOUT: WorkspaceLayout = {
  presetName: "default-readonly",
  tickers: ["ACME", "NOVA", "GLOB", "VRTX-SIM"],
  readOnly: true,
  source: "local-default-fallback",
  pscCidr: "10.16.200.0/24",
  spannerLayoutBytes: 0,
};

export function loadWorkspaceWithPscFallback(
  pscReachable: boolean,
  remotePresetName?: string
): WorkspaceLayout {
  if (!pscReachable || !remotePresetName) {
    return { ...DEFAULT_READ_ONLY_LAYOUT };
  }
  return {
    presetName: remotePresetName,
    tickers: ["ACME", "NOVA", "GLOB", "VRTX-SIM"],
    readOnly: false,
    source: "mongodb-psc",
    pscCidr: "10.16.200.0/24",
    spannerLayoutBytes: 0,
  };
}
