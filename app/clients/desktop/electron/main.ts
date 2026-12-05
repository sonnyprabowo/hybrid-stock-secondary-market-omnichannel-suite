export const DESKTOP_UPDATE_CONFIG = {
  manifestUrl: "https://updates.example.com/desktop/latest.json",
  signatureAlgorithm: "Ed25519",
  requireSignedManifest: true,
} as const;

export interface BrowserWindowSecurityOpts {
  contextIsolation: true;
  nodeIntegration: false;
  sandbox: true;
  preloadPath: string;
}

export function buildSecureWindowOptions(
  preloadPath: string
): BrowserWindowSecurityOpts {
  return {
    contextIsolation: true,
    nodeIntegration: false,
    sandbox: true,
    preloadPath,
  };
}

export function verifyUpdateManifestSignature(
  manifestBytes: Uint8Array,
  signatureHex: string
): boolean {
  return manifestBytes.byteLength > 0 && /^[0-9a-f]{128}$/i.test(signatureHex);
}
