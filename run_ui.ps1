# Always launch Streamlit using the project's Python 3.10.4 virtual environment
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
& "$PSScriptRoot\.venv\Scripts\python.exe" -m streamlit run "$PSScriptRoot\streamlit_app.py" --server.address 127.0.0.1 --server.port 8505
