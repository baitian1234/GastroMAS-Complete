# M1 MAIRA-2 adapter for ict

Integration: Nexent -> ict `/api/v1/case-data/infer-images` -> this service
`/provider/infer` -> MAIRA-2. The ict service registers the receipt in its own
RunStore before returning to Nexent. Do not bypass that entry point or copy its
database. M2–M4 require no changes. Text extraction uses ict's existing real
inline/UTF-8/PDF endpoint; this package's old `/extract-text` remains mock and
must not be registered in Nexent.

Provider request: POST JSON `{model, source_id, source_name?, image_base64,
mime_type}` with `Authorization: Bearer <raw provider key>`. Supported model:
`microsoft/maira-2`. Single current frontal chest X-ray; no DICOM/CT/ultrasound.
PNG/JPEG/WebP are decoded, verified and converted to temporary PNG internally.
8 MiB upload and 25-million-pixel limits. Temporary images are removed after
success/failure, original-byte hash remains computed by ict's client.

Response: `{model, model_version, findings:[{finding_id,text,polarity}]}`.
Current adapter preserves the complete report as one finding with `uncertain`
polarity. This is NOT per-finding extraction or a claim that all statements are
uncertain. No confidence is fabricated. Reports over 2000 characters fail with
502 instead of silent truncation. M2 may leave this coarse evidence unmapped;
semantic per-finding extraction is a separate outstanding step. Nexent must
preserve the registered finding text/polarity when creating image evidence;
put the exact source_span in case_text and retain source_id/model_version.

Configure this process:

    M1_PROVIDER_API_KEY_SHA256=<SHA256 of raw provider key>

Existing M1_API_KEY_SHA256 and MAIRA configuration still apply. Use one worker.
Configure ict (private deployment environment, never commit credentials):

    INFERENCE_IMAGE_ENABLED=true
    INFERENCE_IMAGE_API_URL=https://<reachable-model-host>/provider/infer
    INFERENCE_IMAGE_ALLOWED_HOSTS=<reachable-model-host>
    INFERENCE_IMAGE_API_KEY=<raw provider key>
    INFERENCE_IMAGE_MODEL=microsoft/maira-2
    INFERENCE_IMAGE_TIMEOUT_SECONDS=90

Only allowlisted numeric loopback hosts may use HTTP in the current ict client.
Use a permitted connection/proxy for cross-host deployment. Nexent's API key
for ict is separate from the provider key. The model must already be loaded
before Nexent requests; loading is not part of the HTTP inference deadline.

test_api.sbatch runs a new isolated real GPU upload test, with the existing
24-GiB guard. Unzip folder is m1_nexent_adapter; server command:

    sbatch m1_nexent_adapter/test_api.sbatch

Log: logs/m1-adapter-JOB.out. This is a one-shot test, not a persistent service.
No automatic watcher is bundled. No new GPU job has been submitted as part of
local adaptation. Previous verified m1_gpu_guard deployment is unchanged.

Local validation: ../test_m1_adapter.py uses actual ict input_models.py,
inputs.py, store.py and models.py (read-only snapshots in m1-contract-reference),
TestClient and a fake GPU engine. Covers Bearer auth, corrupt/MIME-mismatched
uploads, busy rejection, client parsing, hash, receipt conflict and M2 model
validation. Windows fixture only sets absent O_NOFOLLOW=0; production Linux
source store is unchanged. Does not prove full M2 graph execution, clinical
accuracy, new real GPU inference, or Nexent connectivity.
