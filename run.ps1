$ErrorActionPreference = 'Stop'
if (-not (Test-Path '.env')) {
    Copy-Item '.env.example' '.env'
    Write-Host 'Arquivo .env criado. Configure SPOTIFY_CLIENT_ID e MUSICBRAINZ_CONTACT para conectar serviços externos.'
}
docker compose up --build -d
Write-Host 'Abra http://127.0.0.1:8000'
