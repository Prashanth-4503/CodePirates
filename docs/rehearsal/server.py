import itertools
import json
import os
import time

import httpx
import uvicorn

from api import intelligence, main, notifications, runner
from api.catalog import TEMPLATES

assert "host=/tmp/pl-rehearsal-" in os.environ["DATABASE_URL"]
os.environ["PROOFLOOP_ASSESSMENT_WORKER"] = "1"
os.environ["GROQ_API_KEY"] = "test-event-fixture"
calls = itertools.count()


def reply(url, **kw):
    assert url == "https://api.groq.com/openai/v1/chat/completions"
    n = next(calls)
    time.sleep(0.25)
    if n == 0:
        return httpx.Response(429, headers={"Retry-After": "1.2"})
    last = kw["json"]["messages"][-1]["content"]
    code = runner.ADAPTER if "Repair" in last else TEMPLATES[0]["reference"]
    code += f"\n# distinct proposal {n}\n"
    if "negative control" in last:
        code = "def postprocess(result):\n    return result or None\n"
    return httpx.Response(
        200,
        request=httpx.Request("POST", url),
        json={
            "usage": {"prompt_tokens": 500, "completion_tokens": 100},
            "choices": [
                {
                    "message": {
                        "content": json.dumps({"message": "Fixture", "code": code})
                    }
                }
            ],
        },
    )


intelligence.httpx.post = reply
assert notifications.mail_mode() == "disabled"
uvicorn.run(
    main.app, uds=os.environ["API_SOCKET"], access_log=False, timeout_keep_alive=65
)
