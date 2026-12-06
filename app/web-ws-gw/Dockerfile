# syntax=docker/dockerfile:1
# Build from app/web-ws-gw/:
#   docker build -f app/web-ws-gw/Dockerfile -t web-ws-gw:v1.0.0 app/web-ws-gw/
FROM golang:1.24-bookworm AS builder

WORKDIR /src
COPY go.mod go.sum ./
COPY *.go ./
COPY cmd/ ./cmd/

RUN CGO_ENABLED=0 GOOS=linux go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/web-ws-gw ./cmd/server

FROM gcr.io/distroless/static-debian12:nonroot
USER 65532:65532
COPY --from=builder /out/web-ws-gw /usr/local/bin/web-ws-gw
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/web-ws-gw"]
