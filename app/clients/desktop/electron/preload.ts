export interface DesktopBridge {
  grpcEndpoint: "https://grpc.example.com";
  subscribeDepth: (symbol: "ACME" | "NOVA" | "GLOB" | "VRTX-SIM") => void;
  getLocaleBundle: (locale: "en-US" | "es-ES") => string;
}

export function createDesktopBridge(): DesktopBridge {
  return {
    grpcEndpoint: "https://grpc.example.com",
    subscribeDepth: (_symbol) => {
      // Bound to native Rust core gRPC channel via IPC
    },
    getLocaleBundle: (locale) => locale,
  };
}
