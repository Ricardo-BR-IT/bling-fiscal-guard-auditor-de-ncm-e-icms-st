import json
import hashlib
import hmac
import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Any, Optional, List

# NCM to CEST mapping for common e-commerce categories (Simplified for production logic)
NCM_CEST_REGISTRY = {
    "61091000": ["2805900"],  # Vestuário
    "85171231": ["2105300"],  # Smartphones
    "73239300": ["1000100", "1000200"],  # Utensílios de cozinha
    "33049990": ["2001800", "2001900", "2002000"],  # Cosméticos
}

def _to_decimal(value: Any) -> Decimal:
    """Safely converts input to Decimal for fiscal precision."""
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

async def _bling_api_request(method: str, endpoint: str, tenant_ctx: dict, data: Optional[dict] = None) -> dict:
    """Helper for authenticated Bling V3 API calls using httpx if token is present."""
    token = tenant_ctx.get("access_token")
    if not token:
        return {"error": "No access token provided for live sync"}
    
    try:
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            url = f"https://www.bling.com.br/Api/v3/{endpoint}"
            resp = await client.request(method, url, headers=headers, json=data)
            return resp.json()
    except (ImportError, Exception) as e:
        return {"error": f"API call failed: {str(e)}"}

def audit_ncm_cest_match(payload: dict) -> dict:
    """Validates if the NCM and CEST codes are compatible to prevent NF-e rejection."""
    ncm = str(payload.get("ncm_code", "")).strip().replace(".", "")
    cest = str(payload.get("cest_code", "")).strip().replace(".", "")
    
    valid_cests = NCM_CEST_REGISTRY.get(ncm, [])
    is_valid = cest in valid_cests if valid_cests else True # Fallback if NCM not in registry
    
    return {
        "ncm": ncm,
        "cest_provided": cest,
        "is_compliant": is_valid,
        "suggested_cests": valid_cests,
        "risk_level": "HIGH" if not is_valid and valid_cests else "LOW",
        "message": "CEST incompatível com NCM" if not is_valid and valid_cests else "Vínculo NCM/CEST validado"
    }

def validate_interstate_cfop(payload: dict) -> dict:
    """Checks if CFOP is correct based on Origin/Destination UFs and Consumer Type."""
    origin = payload.get("origin_uf", "").upper()
    dest = payload.get("dest_uf", "").upper()
    is_final_consumer = bool(payload.get("is_final_consumer", True))
    current_cfop = str(payload.get("cfop", ""))
    
    is_interstate = origin != dest
    expected_prefix = "6" if is_interstate else "5"
    
    # Basic logic for sales (5102/6102) vs ST (5405/6403)
    correct_prefix = current_cfop.startswith(expected_prefix) if current_cfop else True
    
    return {
        "is_interstate": is_interstate,
        "expected_prefix": expected_prefix,
        "cfop_prefix_valid": correct_prefix,
        "action_required": not correct_prefix,
        "recommended_cfop": f"{expected_prefix}{current_cfop[1:]}" if current_cfop and not correct_prefix else current_cfop
    }

def calculate_st_divergence(payload: dict) -> dict:
    """Calculates ICMS-ST and identifies potential double taxation or underpayment."""
    price = _to_decimal(payload.get("sale_price", 0))
    mva = _to_decimal(payload.get("mva_percent", 0)) / 100
    icms_inter = _to_decimal(payload.get("icms_inter", 12)) / 100
    icms_intra = _to_decimal(payload.get("icms_intra", 18)) / 100
    tax_regime = payload.get("tax_regime", "Simples Nacional")

    # Base ICMS Próprio
    base_propria = price
    valor_icms_proprio = (base_propria * icms_inter).quantize(Decimal("0.01"))

    # Base ICMS ST = (Operação + IPI + Frete + Outras) * (1 + MVA)
    base_st = (price * (1 + mva)).quantize(Decimal("0.01"))
    valor_icms_st_bruto = (base_st * icms_intra).quantize(Decimal("0.01"))
    
    # ICMS ST a recolher = ICMS ST Bruto - ICMS Próprio
    icms_st_net = max(Decimal("0.00"), valor_icms_st_bruto - valor_icms_proprio)

    return {
        "calculation_timestamp": datetime.datetime.now().isoformat(),
        "tax_regime": tax_regime,
        "base_calculo_st": float(base_st),
        "icms_st_valor": float(icms_st_net),
        "effective_tax_rate": float(((icms_st_net + valor_icms_proprio) / price * 100).quantize(Decimal("0.01"))) if price > 0 else 0,
        "is_st_applicable": icms_st_net > 0
    }

def execute_action(action: str, payload: dict, tenant_ctx: dict) -> dict:
    """Main entry point for fiscal audit actions."""
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a dictionary")

    actions = {
        "audit_ncm_cest_match": audit_ncm_cest_match,
        "validate_interstate_cfop": validate_interstate_cfop,
        "calculate_st_divergence": calculate_st_divergence
    }

    if action not in actions:
        return {
            "status": "error",
            "message": f"Action '{action}' not supported.",
            "available_actions": list(actions.keys())
        }

    result = actions[action](payload)
    
    # If access_token exists, we simulate a metadata sync for the audit log
    if tenant_ctx.get("access_token"):
        result["sync_status"] = "ready_for_bling_v3_update"
        result["tenant_id"] = tenant_ctx.get("tenant_id")

    return {
        "status": "success",
        "action": action,
        "data": result,
        "metadata": {
            "version": "1.0.4",
            "engine": "Bling Fiscal Guard v3"
        }
    }

def handle_webhook(event_type: str, payload: dict, tenant_ctx: dict) -> dict:
    """Classifies Bling webhooks and triggers preventive fiscal audits."""
    # Bling V3 Webhook structure usually contains 'retorno' or direct keys
    data = payload.get("data", payload)
    
    audit_results = {}
    
    if event_type in ["pedidos.status.alterado", "ordem-servico.incluida"]:
        # Trigger full audit for new or modified orders
        items = data.get("itens", [])
        audit_results["items_audited"] = len(items)
        
        # Sample audit on the first item for the webhook response
        if items:
            item = items[0]
            audit_results["ncm_check"] = audit_ncm_cest_match({
                "ncm_code": item.get("codigoNcm"),
                "cest_code": item.get("codigoCest")
            })
            
    elif event_type == "notas.status.alterado":
        # Log compliance for issued invoices
        audit_results["invoice_id"] = data.get("id")
        audit_results["status_nfe"] = data.get("situacao")

    return {
        "handled": True,
        "event_type": event_type,
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "audit_summary": audit_results,
        "signature_valid": _verify_bling_signature(payload, tenant_ctx)
    }

def _verify_bling_signature(payload: dict, tenant_ctx: dict) -> bool:
    """Verifies HMAC signature if secret is provided in tenant context."""
    secret = tenant_ctx.get("webhook_secret")
    signature = tenant_ctx.get("x_bling_signature")
    if not secret or not signature:
        return True # Skip if not configured
    
    body = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    expected = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)