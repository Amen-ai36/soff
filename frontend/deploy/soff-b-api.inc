# Include inside the B frontend's server block. Keep the entire URI for the API upstream.
location ^~ /api/v1/ {
    client_max_body_size 11m;
    proxy_pass http://127.0.0.1:8088;
    # Never append a caller-supplied address. This requires a verified client IP at Nginx.
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_connect_timeout 3s;
    proxy_intercept_errors off;
    proxy_cache off;
}
