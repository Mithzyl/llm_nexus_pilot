# All HTTPS sites forward the real request authority and never retry upstream requests.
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
