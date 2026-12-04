# Bling Fiscal Guard: Auditor de NCM e ICMS-ST (BLING)

Audita automaticamente códigos NCM, CEST e CFOP de pedidos e produtos no Bling para prevenir rejeições de NF-e e bitributação de ICMS-ST. O motor valida protocolos interestaduais em tempo real antes da emissão da nota, garantindo conformidade com o regime tributário do lojista.

- **Live Cloud Console & OAuth Install:** https://www.cronorio.com.br/platform-hub/apps/bling/bling-fiscal-guard-auditor-de-ncm-e-icms-st
- **REST Execution Endpoint:** `https://www.cronorio.com.br/platform-hub/api/bling/bling-fiscal-guard-auditor-de-ncm-e-icms-st/execute`
- **Webhook Receiver:** `https://www.cronorio.com.br/platform-hub/webhooks/bling/bling-fiscal-guard-auditor-de-ncm-e-icms-st`
- **Commercial License (Stripe / PIX):** https://www.cronorio.com.br/venture-studio/apps/bling-fiscal-guard-auditor-de-ncm-e-icms-st/checkout.php?plan=Pro&amount=79

## Run Tests Locally
```bash
pytest test_handler.py -v
```
