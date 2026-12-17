#!/usr/bin/env python3
"""Exercise the Azure VM refresh entry point against mocked API pages.

Run with: python3 scripts/test_azure_vm_refresh.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

REFRESH = Path(__file__).resolve().parents[1] / "azure-vm" / "refresh.sh"

# Inject only the HTTP transport and the sleep function into the script's Python.
MOCK_API = """
import io
import json
import os
import time
import urllib.error
import urllib.request

responses = iter(json.loads(os.environ["REFRESH_TEST_RESPONSES"]))

def urlopen(request, timeout):
    print("REQUEST", request.full_url, flush=True)
    response = next(responses)
    if "code" in response:
        headers = {"Retry-After": response["retry"]} if "retry" in response else {}
        raise urllib.error.HTTPError(request.full_url, response["code"], "test", headers, None)
    return io.StringIO(json.dumps(response))

urllib.request.urlopen = urlopen
time.sleep = lambda seconds: print("WAIT", seconds, flush=True)
"""

def refresh(responses):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copy2(REFRESH, root / "refresh.sh")
        (root / "sitecustomize.py").write_text(MOCK_API, encoding="utf-8")
        (root / "index.html").write_text(
            'const REGIONS = [\n];\nconst FAMILIES = [\n'
            '  {"sizes": ["D2_v5"]}\n];\n',
            encoding="utf-8",
        )
        data = root / "data.json"
        data.write_text("last good snapshot", encoding="utf-8")
        result = subprocess.run(
            [str(root / "refresh.sh")], capture_output=True, text=True, timeout=10,
            env={**os.environ, "PYTHONPATH": tmp, "REFRESH_TEST_RESPONSES": json.dumps(responses)},
        )
        return result, data.read_text(encoding="utf-8")


second_url = "https://prices.azure.com/mock-next-page"
first_page = {"Items": [], "NextPageLink": second_url}
valid_page = {"Items": [{"armSkuName": "Standard_D2_v5", "retailPrice": 0.125}]}
throttled = {"code": 429}

result, output = refresh([first_page, {"code": 429, "retry": "7"}, throttled, valid_page])
assert result.returncode == 0, result.stderr
assert result.stdout.count(f"REQUEST {second_url}") == 3, result.stdout
assert "WAIT 7" in result.stdout and "WAIT 4" in result.stdout, result.stdout
assert json.loads(output)["families"][0]["specs"]["D2_v5"]["price"] == 0.125

result, output = refresh([first_page, {"code": 429, "retry": "Wed, 21 Oct 2015 07:28:00 GMT"}, valid_page])
assert result.returncode == 0 and "WAIT 0" in result.stdout, result.stderr

result, output = refresh([first_page, *([throttled] * 5)])
assert result.returncode != 0 and "HTTP Error 429" in result.stderr, result.stderr
assert result.stdout.count(f"REQUEST {second_url}") == 5, result.stdout
assert output == "last good snapshot"

for error, expected in [({"code": 429, "retry": "121"}, "429"), ({"code": 404}, "404")]:
    result, output = refresh([first_page, error])
    assert result.returncode != 0 and f"HTTP Error {expected}" in result.stderr, result.stderr
    assert result.stdout.count(f"REQUEST {second_url}") == 1, result.stdout
    assert "WAIT" not in result.stdout and output == "last good snapshot"

print("Azure VM refresh: 5 scenarios passed")
