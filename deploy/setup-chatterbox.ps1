# Isolate PyTorch from the app's CTranslate2 / faster-whisper runtime.
$ErrorActionPreference = "Stop"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $app = ".\.venv\Scripts\python.exe"
    $py = ".\data\tts\Scripts\python.exe"
    function Install-SpeechPackages {
        & $py -m pip install --disable-pip-version-check @args
        if ($LASTEXITCODE) { throw "TTS dependency installation failed" }
    }
    & $app -m venv data\tts
    if ($LASTEXITCODE) { throw "Could not create data\tts" }
    Install-SpeechPackages torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128
    Install-SpeechPackages numpy==1.26.4 librosa==0.11.0 transformers==5.2.0 diffusers==0.29.0 safetensors==0.5.3 spacy-pkuseg pykakasi==2.3.0 pyloudnorm omegaconf soundfile einops "setuptools<81" ml-dtypes==0.5.4 onnx==1.24.0
    # Override Chatterbox's older torch pins for Blackwell. Omit Gradio and pre-commit.
    Install-SpeechPackages --no-deps chatterbox-tts==0.1.7 resemble-perth==1.0.1 s3tokenizer==0.3.0 conformer==0.3.2
    & $py -c "import torch; from chatterbox.tts_turbo import ChatterboxTurboTTS; print(torch.cuda.get_device_name(0))"
    if ($LASTEXITCODE) { throw "Check GPU driver and dependencies" }
    & $py -c "from huggingface_hub import snapshot_download; snapshot_download('ResembleAI/chatterbox-turbo', revision='749d1c1a46eb10492095d68fbcf55691ccf137cd', local_dir='data/chatterbox-turbo', allow_patterns=['*.json','*.txt','*.yaml','conds.pt','ve.safetensors','t3_turbo_v1.safetensors','s3gen_meanflow.safetensors'])"
    if ($LASTEXITCODE) { throw "Speech model download failed" }
} finally {
    Pop-Location
}
