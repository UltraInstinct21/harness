// zen-bun-sidecar: forwards HTTP requests to a target URL using a
// Bun-identical TLS ClientHello (uTLS preset) and HTTP/1.1 wire layout, so
// strict gateways that fingerprint the official OpenCode (Bun) client accept
// the traffic. Protocol: POST /forward with header X-Zen-Target: <url> and
// the raw request body; the upstream status, headers, and body stream back.
package main

import (
	"bufio"
	"compress/gzip"
	"compress/zlib"
	"context"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/textproto"
	"net/url"
	"os"
	"sort"
	"strconv"
	"strings"
	"time"

	utls "github.com/refraction-networking/utls"
)

func bunClientHello() *utls.ClientHelloSpec {
	return &utls.ClientHelloSpec{
		TLSVersMin: utls.VersionTLS12,
		TLSVersMax: utls.VersionTLS13,
		CipherSuites: []uint16{
			utls.TLS_AES_128_GCM_SHA256, utls.TLS_AES_256_GCM_SHA384,
			utls.TLS_CHACHA20_POLY1305_SHA256,
			utls.TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256, utls.TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256,
			utls.TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384, utls.TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384,
			utls.TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256, utls.TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256,
			utls.TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA, utls.TLS_ECDHE_RSA_WITH_AES_128_CBC_SHA,
			utls.TLS_ECDHE_ECDSA_WITH_AES_256_CBC_SHA, utls.TLS_ECDHE_RSA_WITH_AES_256_CBC_SHA,
			utls.TLS_RSA_WITH_AES_128_GCM_SHA256, utls.TLS_RSA_WITH_AES_256_GCM_SHA384,
			utls.TLS_RSA_WITH_AES_128_CBC_SHA, utls.TLS_RSA_WITH_AES_256_CBC_SHA,
		},
		CompressionMethods: []uint8{0},
		Extensions: []utls.TLSExtension{
			&utls.SNIExtension{},
			&utls.ExtendedMasterSecretExtension{},
			&utls.RenegotiationInfoExtension{Renegotiation: utls.RenegotiateOnceAsClient},
			&utls.SupportedCurvesExtension{Curves: []utls.CurveID{utls.X25519MLKEM768, utls.X25519, utls.CurveP256, utls.CurveP384}},
			&utls.SupportedPointsExtension{SupportedPoints: []uint8{0}},
			&utls.SessionTicketExtension{},
			&utls.ALPNExtension{AlpnProtocols: []string{"http/1.1"}},
			&utls.StatusRequestExtension{},
			&utls.SignatureAlgorithmsExtension{SupportedSignatureAlgorithms: []utls.SignatureScheme{
				utls.ECDSAWithP256AndSHA256, utls.PSSWithSHA256, utls.PKCS1WithSHA256,
				utls.ECDSAWithP384AndSHA384, utls.PSSWithSHA384, utls.PKCS1WithSHA384,
				utls.PSSWithSHA512, utls.PKCS1WithSHA512, utls.PKCS1WithSHA1,
			}},
			&utls.SCTExtension{},
			&utls.KeyShareExtension{KeyShares: []utls.KeyShare{{Group: utls.X25519MLKEM768}, {Group: utls.X25519}}},
			&utls.PSKKeyExchangeModesExtension{Modes: []uint8{utls.PskModeDHE}},
			&utls.SupportedVersionsExtension{Versions: []uint16{utls.VersionTLS13, utls.VersionTLS12}},
		},
	}
}

var commonHeaders = []string{
	"Accept", "Accept-Charset", "Accept-Encoding", "Accept-Language", "Authorization", "Cache-Control",
	"Connection", "Content-Encoding", "Content-Language", "Content-Length", "Content-Type", "Cookie", "DNT",
	"Expect", "Host", "If-None-Match", "Keep-Alive", "Last-Event-Id", "Origin", "Pragma",
	"Proxy-Authorization", "Range", "Referer", "Sec-Fetch-Mode", "TE", "Upgrade-Insecure-Requests",
	"User-Agent",
}

func buildHead(method string, u *url.URL, headers map[string]string, bodyLen int) []byte {
	hasBody := bodyLen > 0
	var b strings.Builder
	b.WriteString(method + " " + u.RequestURI() + " HTTP/1.1\r\n")
	remaining := map[string]string{}
	for k, v := range headers {
		remaining[strings.ToLower(k)] = v
	}
	_, hadUA := headers["User-Agent"]
	delete(remaining, "host")
	delete(remaining, "connection")
	delete(remaining, "accept-encoding")
	wroteLen := false
	for _, name := range commonHeaders {
		lower := strings.ToLower(name)
		if lower == "content-length" {
			if hasBody {
				b.WriteString(name + ": " + strconv.Itoa(bodyLen) + "\r\n")
				wroteLen = true
			}
			delete(remaining, lower)
			continue
		}
		if lower == "connection" {
			continue
		}
		if v, ok := remaining[lower]; ok {
			if name == "Accept" && v == "*/*" {
				delete(remaining, lower)
				continue
			}
			b.WriteString(name + ": " + v + "\r\n")
			delete(remaining, lower)
		}
	}
	names := make([]string, 0, len(remaining))
	for n := range remaining {
		names = append(names, n)
	}
	sort.Strings(names)
	for _, n := range names {
		b.WriteString(n + ": " + remaining[n] + "\r\n")
	}
	b.WriteString("Connection: keep-alive\r\n")
	if !hadUA {
		b.WriteString("User-Agent: Bun/1.4.3\r\n")
	}
	b.WriteString("Accept: */*\r\n")
	host := u.Host
	if u.Scheme == "https" {
		host = strings.TrimSuffix(host, ":443")
	} else {
		host = strings.TrimSuffix(host, ":80")
	}
	b.WriteString("Host: " + host + "\r\n")
	b.WriteString("Accept-Encoding: gzip, deflate, br, zstd\r\n")
	if hasBody && !wroteLen {
		b.WriteString("Content-Length: " + strconv.Itoa(bodyLen) + "\r\n")
	}
	b.WriteString("\r\n")
	return []byte(b.String())
}

type flushWriter struct{ w http.ResponseWriter }

func (f flushWriter) Write(p []byte) (int, error) {
	n, err := f.w.Write(p)
	if fl, ok := f.w.(http.Flusher); ok {
		fl.Flush()
	}
	return n, err
}

func forward(w http.ResponseWriter, r *http.Request) {
	u, err := url.Parse(r.Header.Get("X-Zen-Target"))
	if err != nil || u.Host == "" {
		http.Error(w, "bad X-Zen-Target", http.StatusBadRequest)
		return
	}
	body, err := io.ReadAll(r.Body)
	if err != nil {
		http.Error(w, "read body: "+err.Error(), http.StatusBadRequest)
		return
	}
	headers := map[string]string{}
	for name, values := range r.Header {
		if strings.HasPrefix(strings.ToLower(name), "x-zen-") {
			continue
		}
		headers[textproto.CanonicalMIMEHeaderKey(name)] = strings.Join(values, ", ")
	}
	port := u.Port()
	if port == "" {
		if u.Scheme == "https" {
			port = "443"
		} else {
			port = "80"
		}
	}
	addr := net.JoinHostPort(u.Hostname(), port)
	dialer := net.Dialer{Timeout: 30 * time.Second}
	rawConn, err := dialer.DialContext(r.Context(), "tcp", addr)
	if err != nil {
		http.Error(w, "dial: "+err.Error(), http.StatusBadGateway)
		return
	}
	var conn net.Conn = rawConn
	if u.Scheme == "https" {
		tlsConn := utls.UClient(rawConn, &utls.Config{ServerName: u.Hostname()}, utls.HelloCustom)
		if err := tlsConn.ApplyPreset(bunClientHello()); err != nil {
			rawConn.Close()
			http.Error(w, "preset: "+err.Error(), http.StatusBadGateway)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 30*time.Second)
		defer cancel()
		if err := tlsConn.HandshakeContext(ctx); err != nil {
			rawConn.Close()
			http.Error(w, "handshake: "+err.Error(), http.StatusBadGateway)
			return
		}
		conn = tlsConn
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(10 * time.Minute))
	method := r.Header.Get("X-Zen-Method")
	if method == "" {
		method = http.MethodPost
	}
	if _, err := conn.Write(buildHead(method, u, headers, len(body))); err != nil {
		http.Error(w, "write: "+err.Error(), http.StatusBadGateway)
		return
	}
	if len(body) > 0 {
		if _, err := conn.Write(body); err != nil {
			http.Error(w, "write body: "+err.Error(), http.StatusBadGateway)
			return
		}
	}
	resp, err := http.ReadResponse(bufio.NewReader(conn), &http.Request{Method: method})
	if err != nil {
		http.Error(w, "read response: "+err.Error(), http.StatusBadGateway)
		return
	}
	defer resp.Body.Close()
	out := w.Header()
	for k, vs := range resp.Header {
		if strings.EqualFold(k, "Transfer-Encoding") || strings.EqualFold(k, "Connection") {
			continue
		}
		for _, v := range vs {
			out.Add(k, v)
		}
	}
	bodyReader := resp.Body
	encoding := strings.ToLower(resp.Header.Get("Content-Encoding"))
	switch {
	case strings.Contains(encoding, "gzip"):
		if gz, err := gzip.NewReader(resp.Body); err == nil {
			defer gz.Close()
			bodyReader = gz
			out.Del("Content-Encoding")
			out.Del("Content-Length")
		}
	case strings.Contains(encoding, "deflate"):
		if zr, err := zlib.NewReader(resp.Body); err == nil {
			defer zr.Close()
			bodyReader = zr
			out.Del("Content-Encoding")
			out.Del("Content-Length")
		}
	}
	w.WriteHeader(resp.StatusCode)
	_, _ = io.Copy(flushWriter{w}, bodyReader)
}

func main() {
	listen := flag.String("listen", "127.0.0.1:14141", "listen address")
	flag.Parse()
	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	})
	mux.HandleFunc("/forward", forward)
	srv := &http.Server{Addr: *listen, Handler: mux}
	fmt.Fprintln(os.Stderr, "zen-bun-sidecar listening on", *listen)
	_ = srv.ListenAndServe()
}
