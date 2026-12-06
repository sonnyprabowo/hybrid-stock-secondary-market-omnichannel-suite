# syntax=docker/dockerfile:1
# Build from app/desktop-grpc-gw/:
#   docker build -f app/desktop-grpc-gw/Dockerfile -t desktop-grpc-gw:v1.0.0 app/desktop-grpc-gw/
FROM rust:1.83-bookworm AS builder

WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src/ ./src/

RUN cargo build --release --locked

FROM gcr.io/distroless/cc-debian12:nonroot
USER 65532:65532
COPY --from=builder /src/target/release/desktop-grpc-gw /usr/local/bin/desktop-grpc-gw
EXPOSE 9090
ENTRYPOINT ["/usr/local/bin/desktop-grpc-gw"]
