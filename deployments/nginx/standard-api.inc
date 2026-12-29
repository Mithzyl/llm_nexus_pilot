# Exact standard API allowlist for the legacy IP and API-only domain.
include /etc/nexus/proxy.inc;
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
