# syntax=docker/dockerfile:1
# Build from app/mobile-delta-gw/:
#   docker build -f app/mobile-delta-gw/Dockerfile -t mobile-delta-gw:v1.0.0 app/mobile-delta-gw/
FROM golang:1.27-bookworm AS builder

WORKDIR /src
COPY go.mod go.sum ./
COPY *.go ./
COPY cmd/ ./cmd/

RUN CGO_ENABLED=0 GOOS=linux go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/mobile-delta-gw ./cmd/server

FROM gcr.io/distroless/static-debian12:nonroot
USER 65532:65532
COPY --from=builder /out/mobile-delta-gw /usr/local/bin/mobile-delta-gw
EXPOSE 8081
ENTRYPOINT ["/usr/local/bin/mobile-delta-gw"]
