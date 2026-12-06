# syntax=docker/dockerfile:1
# Build from app/risk-fix-sequencer/:
#   docker build -f app/risk-fix-sequencer/Dockerfile -t risk-fix-sequencer:v1.0.0 app/risk-fix-sequencer/
FROM rust:1.83-bookworm AS builder

WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src/ ./src/

RUN cargo build --release --locked

FROM gcr.io/distroless/cc-debian12:nonroot
USER 65532:65532
COPY --from=builder /src/target/release/risk-fix-sequencer /usr/local/bin/risk-fix-sequencer
EXPOSE 8443 9443
ENTRYPOINT ["/usr/local/bin/risk-fix-sequencer"]
