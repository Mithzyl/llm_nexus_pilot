# The original IP and the dedicated workbench share the exact same Web and BFF.
set $web_upstream http://web:3000;
location = /api/nexus/auth/login {
    limit_req zone=login burst=5 nodelay;
    proxy_pass $web_upstream;
}
location /api/nexus/ {
    limit_req zone=api burst=30 nodelay;
    proxy_pass $web_upstream;
}
# The workspace uses its existing Web BFF, never the internal FastAPI routes.
location = /api/v1 { return 404; }
location /api/v1/ { return 404; }
location = /docs { return 404; }
location = /redoc { return 404; }
location = /openapi.json { return 404; }
location / { proxy_pass $web_upstream; }
