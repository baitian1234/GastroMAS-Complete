"""Check CUDA logical device 0 without importing torch. Exit 42 on rejection."""
import ctypes as C
import ctypes.util
import glob,json,os,sys
from pathlib import Path

def evaluate(count,free_bytes,minimum):
    if count != 1:raise RuntimeError("Expected exactly one CUDA-visible GPU; refusing ambiguous allocation")
    if free_bytes < minimum:raise RuntimeError("Insufficient free GPU memory; no model will be loaded")

def check():
    if not os.environ.get("SLURM_JOB_ID"):raise RuntimeError("Slurm GPU allocation is required")
    visible=os.environ.get("CUDA_VISIBLE_DEVICES","")
    if not visible.strip():raise RuntimeError("CUDA_VISIBLE_DEVICES is missing; refusing to select a physical GPU")
    print("GPU_GUARD: job=",os.environ["SLURM_JOB_ID"],"CUDA_VISIBLE_DEVICES=",visible,flush=True)
    minimum=float(os.environ.get("M1_MIN_FREE_GIB","24"))
    if not 1<=minimum<=1000:raise ValueError("Invalid memory threshold")
    candidates=[]
    found=C.util.find_library("cudart") if hasattr(C,"util") else None
    if found:candidates.append(found)
    site="/scratch/lihao4/software/miniconda3/envs/moviechat/lib/python3.10/site-packages"
    for pattern in [site+"/nvidia/cuda_runtime/lib/libcudart.so*",site+"/torch/lib/libcudart.so*","/usr/local/cuda/lib64/libcudart.so*","/scratch/lihao4/software/miniconda3/envs/moviechat/lib/libcudart.so*"]:
        candidates.extend(glob.glob(pattern))
    runtime=None
    for path in candidates:
        try:runtime=C.CDLL(path);break
        except OSError:pass
    if runtime is None:raise RuntimeError("Cannot locate CUDA runtime; stop instead of guessing GPU mapping")
    def ok(code):
        if code:raise RuntimeError("CUDA runtime error code "+str(code))
    runtime.cudaGetDeviceCount.argtypes=[C.POINTER(C.c_int)]
    runtime.cudaSetDevice.argtypes=[C.c_int]
    runtime.cudaMemGetInfo.argtypes=[C.POINTER(C.c_size_t),C.POINTER(C.c_size_t)]
    class UUID(C.Structure):_fields_=[("bytes",C.c_ubyte*16)]
    count=C.c_int();ok(runtime.cudaGetDeviceCount(C.byref(count)))
    if count.value!=1:raise RuntimeError("Expected exactly one CUDA-visible GPU, got "+str(count.value))
    ok(runtime.cudaSetDevice(0))
    free=C.c_size_t();total=C.c_size_t();ok(runtime.cudaMemGetInfo(C.byref(free),C.byref(total)))
    # Query the runtime's current context through the driver API. Driver device
    # ordinals need not match CUDA_VISIBLE_DEVICES runtime ordinals.
    driver=C.CDLL("libcuda.so.1")
    driver.cuCtxGetDevice.argtypes=[C.POINTER(C.c_int)]
    device=C.c_int();ok(driver.cuCtxGetDevice(C.byref(device)))
    get_uuid=getattr(driver,"cuDeviceGetUuid_v2",None)
    if get_uuid is None:get_uuid=driver.cuDeviceGetUuid
    get_uuid.argtypes=[C.POINTER(UUID),C.c_int]
    uuid=UUID();ok(get_uuid(C.byref(uuid),device.value))
    import uuid as U
    gpu_uuid="GPU-"+str(U.UUID(bytes=bytes(uuid.bytes)))
    result={"job_id":os.environ["SLURM_JOB_ID"],"cuda_visible_devices":visible,"logical_device":0,"gpu_uuid":gpu_uuid,
            "free_gib":round(free.value/1024**3,2),"total_gib":round(total.value/1024**3,2),"minimum_free_gib":minimum}
    print("GPU_GUARD:",json.dumps(result),flush=True)
    evaluate(count.value,free.value,minimum*1024**3)
    Path(os.environ["M1_GPU_REPORT"]).write_text(json.dumps(result,indent=2))
    Path(os.environ["M1_GPU_UUID_FILE"]).write_text(gpu_uuid)
    print("GPU_GUARD_PASS: sufficient memory, continuing real API test",flush=True)

if __name__=="__main__":
    try:check()
    except Exception as e:
        print("GPU_GUARD_STOP:",str(e),flush=True)
        sys.exit(42)
