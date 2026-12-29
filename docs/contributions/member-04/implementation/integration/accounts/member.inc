location ^~ /member/ {
    client_max_body_size 2300k;
    limit_except GET POST { deny all; }
    limit_req zone=soff_member_write burst=12 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:17641;
    proxy_set_header Host $host;
    proxy_set_header Authorization "";
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_cache off;
    proxy_read_timeout 55s;
}
