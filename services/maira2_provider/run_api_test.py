"""Run a loopback-only GPU API smoke test inside a Slurm allocation."""
import os, sys, socket, subprocess, time, secrets, hashlib, json
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
if not os.environ.get("SLURM_JOB_ID"):
    raise RuntimeError("Run inside a Slurm GPU job, not on the login node")
# Fail before loading weights if API dependencies are missing.
import fastapi, uvicorn, pydantic
if int(pydantic.__version__.split(".")[0]) < 2:
    raise RuntimeError("Pydantic 2 is required")
key=secrets.token_urlsafe(32)
os.environ["M1_API_KEY_SHA256"]=hashlib.sha256(key.encode()).hexdigest()
os.environ["M1_PROVIDER_API_KEY_SHA256"]=hashlib.sha256(key.encode()).hexdigest()
with socket.socket() as probe:
    probe.bind(("127.0.0.1",0));port=probe.getsockname()[1]
base=f"http://127.0.0.1:{port}"
def call(path, payload=None, auth=True, timeout=15):
    headers={"Content-Type":"application/json"}
    if auth:
        headers["Authorization" if path == "/provider/infer" else "X-API-Key"] = ("Bearer " if path == "/provider/infer" else "") + key
    req=Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
    try:
        with urlopen(req,timeout=timeout) as r:return r.status,json.load(r)
    except HTTPError as e:return e.code,json.load(e)
print("Starting real API, waiting for model load; no key is logged",flush=True)
process=subprocess.Popen([sys.executable,"-m","uvicorn","main:app","--host","127.0.0.1","--port",str(port)],env=os.environ.copy())
try:
    deadline=time.monotonic()+4800
    while True:
        if process.poll() is not None:raise RuntimeError("API exited during startup; inspect log")
        try:
            status,ready=call("/ready")
            if status==200 and ready["ready"]:break
        except (URLError,TimeoutError,OSError):pass
        if time.monotonic()>deadline:raise TimeoutError("Model startup exceeded 80 minutes")
        time.sleep(10)
    import base64
    image=Path(os.environ["M1_IMAGE_DIR"])/"CXR145_IM-0290-1001.png"
    payload={"model":"microsoft/maira-2", "source_id":"CXR145-frontal",
             "image_base64":base64.b64encode(image.read_bytes()).decode(), "mime_type":"image/png"}
    assert call("/provider/infer",payload,auth=False)[0]==401
    status,result=call("/provider/infer",payload,timeout=120)
    assert status==200,(status,result)
    assert set(result)=={"model","model_version","findings"}
    assert result["model"]=="microsoft/maira-2"
    assert result["findings"][0]["text"].strip()
    assert result["findings"][0]["polarity"]=="uncertain"
    output=Path(os.environ["M1_TEST_OUTPUT"])
    output.write_text(json.dumps({"slurm_job_id":os.environ["SLURM_JOB_ID"],"tests":{"missing_key":401,"real_inference":200,"provider_contract":True},"result":result},ensure_ascii=False,indent=2),encoding="utf-8")
    print("PASS: real HTTP inference, Bearer authentication and ict provider contract; result: "+str(output),flush=True)
finally:
    process.terminate()
    try:process.wait(timeout=30)
    except subprocess.TimeoutExpired:process.kill();process.wait()
