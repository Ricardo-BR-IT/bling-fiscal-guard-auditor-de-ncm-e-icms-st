import pytest
import json
import hmac
import hashlib
from decimal import Decimal
from handler import execute_action, handle_webhook

@pytest.fixture
def tenant_context():
    """Provides a standard tenant context for testing."""
    return {
        "tenant_id": "12345",
        "access_token": "mock_token_abc",
        "webhook_secret": "top_secret_key"
    }

def test_audit_ncm_cest_match_primary_payload():
    """
    Requirement 1: Test default sample payload on audit_ncm_cest_match.
    Verifies exact numeric and dictionary invariants for a known valid pair.
    """
    payload = {
        "ncm_code": "61091000",
        "cest_code": "2805900",
        "origin_uf": "SP",
        "dest_uf": "RJ",
        "sale_price": 149.9,
        "tax_regime": "Simples Nacional",
        "is_final_consumer": True
    }
    
    result = execute_action("audit_ncm_cest_match", payload, {})
    
    assert result["status"] == "success"
    assert result["action"] == "audit_ncm_cest_match"
    
    data = result["data"]
    assert data["ncm"] == "61091000"
    assert data["cest_provided"] == "2805900"
    assert data["is_compliant"] is True
    assert data["risk_level"] == "LOW"
    assert "2805900" in data["suggested_cests"]

def test_b2b_fiscal_edge_cases():
    """
    Requirement 2: Test secondary actions with realistic B2B edge-case values.
    Checks interstate CFOP mismatch and complex ICMS-ST calculation.
    """
    # Case A: Interstate CFOP mismatch (SP to MG should be 6xxx, but 5102 provided)
    cfop_payload = {
        "origin_uf": "SP",
        "dest_uf": "MG",
        "cfop": "5102",
        "is_final_consumer": False
    }
    cfop_res = execute_action("validate_interstate_cfop", cfop_payload, {})
    assert cfop_res["data"]["is_interstate"] is True
    assert cfop_res["data"]["cfop_prefix_valid"] is False
    assert cfop_res["data"]["recommended_cfop"] == "6102"

    # Case B: ICMS-ST Calculation with high MVA
    # Price 1000, MVA 50%, Inter 12%, Intra 18%
    # Base ST = 1000 * 1.5 = 1500. ICMS ST Bruto = 1500 * 0.18 = 270.
    # ICMS Proprio = 1000 * 0.12 = 120. Net ST = 270 - 120 = 150.
    st_payload = {
        "sale_price": 1000.00,
        "mva_percent": 50.0,
        "icms_inter": 12.0,
        "icms_intra": 18.0,
        "tax_regime": "Regime Normal"
    }
    st_res = execute_action("calculate_st_divergence", st_payload, {"access_token": "tkn"})
    assert st_res["data"]["icms_st_valor"] == 150.0
    assert st_res["data"]["base_calculo_st"] == 1500.0
    assert st_res["data"]["is_st_applicable"] is True
    assert st_res["data"]["sync_status"] == "ready_for_bling_v3_update"

def test_handle_webhook_integration(tenant_context):
    """
    Requirement 3: Test handle_webhook with realistic Bling event payload.
    Verifies signature validation and item auditing.
    """
    webhook_payload = {
        "data": {
            "id": 998877,
            "itens": [
                {"codigoNcm": "85171231", "codigoCest": "2105300", "descricao": "Smartphone"}
            ]
        }
    }
    
    # Generate valid HMAC signature for the payload
    body_bytes = json.dumps(webhook_payload, separators=(',', ':')).encode('utf-8')
    signature = hmac.new(
        tenant_context["webhook_secret"].encode('utf-8'), 
        body_bytes, 
        hashlib.sha256
    ).hexdigest()
    
    tenant_context["x_bling_signature"] = signature
    
    response = handle_webhook("pedidos.status.alterado", webhook_payload, tenant_context)
    
    assert response["handled"] is True
    assert response["event_type"] == "pedidos.status.alterado"
    assert response["signature_valid"] is True
    assert response["audit_summary"]["items_audited"] == 1
    assert response["audit_summary"]["ncm_check"]["is_compliant"] is True

def test_resilience_and_boundary_values():
    """
    Requirement 4: Boundary / zero / invalid value resilience.
    """
    # 1. Invalid Action Name
    res_invalid = execute_action("non_existent_action", {}, {})
    assert res_invalid["status"] == "error"
    assert "available_actions" in res_invalid

    # 2. Zero Price in ST Calculation (Division by zero check)
    res_zero = execute_action("calculate_st_divergence", {"sale_price": 0}, {})
    assert res_zero["data"]["icms_st_valor"] == 0.0
    assert res_zero["data"]["effective_tax_rate"] == 0

    # 3. NCM not in registry (Should fallback to compliant=True)
    res_unknown_ncm = execute_action("audit_ncm_cest_match", {"ncm_code": "00000000"}, {})
    assert res_unknown_ncm["data"]["is_compliant"] is True
    assert res_unknown_ncm["data"]["risk_level"] == "LOW"

    # 4. Malformed Payload Type
    with pytest.raises(ValueError, match="Payload must be a dictionary"):
        execute_action("audit_ncm_cest_match", "not-a-dict", {})

    # 5. Missing CFOP in validation
    res_no_cfop = execute_action("validate_interstate_cfop", {"origin_uf": "SP", "dest_uf": "SP"}, {})
    assert res_no_cfop["data"]["cfop_prefix_valid"] is True
    assert res_no_cfop["data"]["recommended_cfop"] == ""

def test_ncm_cest_mismatch_risk():
    """Verifies that incompatible NCM/CEST pairs trigger HIGH risk."""
    payload = {
        "ncm_code": "61091000", # Vestuário
        "cest_code": "1000100"  # Utensílios (Incompatible)
    }
    res = execute_action("audit_ncm_cest_match", payload, {})
    assert res["data"]["is_compliant"] is False
    assert res["data"]["risk_level"] == "HIGH"
    assert "CEST incompatível" in res["data"]["message"]

def test_decimal_precision_logic():
    """Ensures _to_decimal (via calculate_st_divergence) handles rounding correctly."""
    # 10.555 should round to 10.56
    payload = {
        "sale_price": 10.555,
        "mva_percent": 0,
        "icms_inter": 0,
        "icms_intra": 10
    }
    res = execute_action("calculate_st_divergence", payload, {})
    # Base ST = 10.56. ICMS ST Bruto = 10.56 * 0.1 = 1.056 -> 1.06
    assert res["data"]["base_calculo_st"] == 10.56
    assert res["data"]["icms_st_valor"] == 1.06

def test_webhook_invoice_status():
    """Tests the 'notas.status.alterado' branch of the webhook handler."""
    payload = {"data": {"id": "NF-123", "situacao": "Autorizada"}}
    res = handle_webhook("notas.status.alterado", payload, {})
    assert res["handled"] is True
    assert res["audit_summary"]["invoice_id"] == "NF-123"
    assert res["audit_summary"]["status_nfe"] == "Autorizada"

if __name__ == "__main__":
    pytest.main([__file__])