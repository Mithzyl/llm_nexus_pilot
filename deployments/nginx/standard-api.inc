# Transport and exact API allowlist shared by the workbench and API-only hosts.
ssl_protocols TLSv1.2 TLSv1.3;
add_header Strict-Transport-Security 'max-age=31536000' always;
add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options DENY always;
add_header Referrer-Policy no-referrer always;
add_header Content-Security-Policy "frame-ancestors 'none'; object-src 'none'; base-uri 'self'" always;
limit_conn clients 20;
# Overwrite client-supplied forwarding identity; API has proxy headers disabled.
proxy_set_header Host $http_host;
proxy_set_header X-Forwarded-Host $http_host;
proxy_set_header X-Forwarded-Proto https;
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header Forwarded "";
proxy_set_header Connection "";
proxy_http_version 1.1;
proxy_read_timeout 700s;
proxy_send_timeout 140s;
proxy_next_upstream off;
proxy_cache off;
proxy_buffering off;
# Re-resolve the two private upstreams after container replacement.
resolver 127.0.0.11 valid=10s ipv6=off;
set $standard_api http://nexus-standard-api:8000;
# Only canonical HTTPS paths, never a client-supplied upstream URI. Forward the
# original Authorization header; Nexus validates personal/App keys and scopes.
location = /v1/models {
    if ($request_uri != "/v1/models") { return 404; }
    if ($request_method != GET) { return 405; }
    limit_req zone=api burst=30 nodelay;
    proxy_pass $standard_api/v1/models;
}
location = /v1/chat/completions {
    if ($request_uri != "/v1/chat/completions") { return 404; }
    if ($request_method != POST) { return 405; }
    limit_req zone=api burst=30 nodelay;
    client_max_body_size 2m;
    proxy_pass $standard_api/v1/chat/completions;
}
location = /v1 { return 404; }
location ^~ /v1/ { return 404; }
