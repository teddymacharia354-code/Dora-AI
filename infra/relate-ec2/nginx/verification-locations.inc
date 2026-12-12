# Include in the existing Dora HTTPS server with its server-level proxy headers.
location ~ ^/api/auth/verify/?$ {
    limit_req zone=dora_verify burst=12 nodelay;
    limit_req_status 429;
    proxy_pass http://dora_api;
}

location ~ ^/api/auth/resend-verification/?$ {
    limit_req zone=dora_resend_verification burst=6 nodelay;
    limit_req_status 429;
    proxy_pass http://dora_api;
}
