# DCR Nexus — Original DCR Source Extractor

This package retrieves the **actual source code** from:

https://github.com/77aravind/DCR-Project

It does not design or create a frontend, rewrite algorithms, or modify the GitHub repository. It clones the repository on your Windows machine and copies the original implementation into a local `DCR-Nexus` workspace.

## Requirements
- Windows 10/11
- Git for Windows
- PowerShell 5.1 or later
- Internet access to GitHub

## Run
1. Extract this ZIP.
2. Open PowerShell in the extracted `DCR-Nexus-Code-Extractor` folder.
3. Run:

   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
   .\scripts\extract_dcr_source.ps1
   ```

By default, it creates `DCR-Nexus` in the current working directory. To choose a path:

```powershell
.\scripts\extract_dcr_source.ps1 -Destination "D:\Projects\DCR-Nexus"
```

The original Python package directories are copied unchanged into `DCR-Nexus\dcr_engine`. Research tests, evaluation, benchmarks, requirements, and the existing Streamlit research app are retained under `DCR-Nexus\research`. The Streamlit app is preserved only as existing repository code; it is not a proposed Nexus frontend.

Secrets (`.env`), local databases, caches, virtual environments, and Git metadata are not copied. `.env.example` is copied only as a template.
