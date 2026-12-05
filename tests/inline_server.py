"""Run disposable live HTTP tests without the sandbox's blocked AnyIO worker bridge."""
import inspect
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import server
from app.proxy import trusted_proxy_settings


async def inline_call(function, *args, **kwargs):
    result = function(*args, **kwargs)
    return await result if inspect.isawaitable(result) else result


server.run_in_threadpool = inline_call

import uvicorn

proxy_headers, forwarded_allow_ips = trusted_proxy_settings(os.environ.get("TRUSTED_PROXY_IPS"))
uvicorn.run(server.app, host=os.environ.get("BIND_ADDRESS", "127.0.0.1"),
            port=int(os.environ.get("APP_PORT", "3000")), access_log=False,
            proxy_headers=proxy_headers, forwarded_allow_ips=forwarded_allow_ips, workers=1)
