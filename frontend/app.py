import os
import requests
import streamlit as st

BACKEND_URL = os.getenv("BACKEND_URL", "http://credit-scoring-service:80")

st.set_page_config(page_title="Credit Scoring Portal", page_icon="🏦", layout="centered")
st.title("🏦 Credit Scoring System")
st.caption(f"Connected to Backend API: `{BACKEND_URL}`")

with st.form("scoring_form"):
    cols = st.columns(4)
    features = []
    for i in range(20):
        val = cols[i % 4].number_input(f"Feature {i}", value=0.1 if i % 2 == 0 else -0.2, step=0.1)
        features.append(val)
    variant = st.selectbox("Model Routing Variant", ["auto (A/B)", "champion", "candidate"])
    submitted = st.form_submit_button("Evaluate Credit Risk")

if submitted:
    headers = {}
    if variant != "auto (A/B)":
        headers["X-Force-Variant"] = variant
    try:
        resp = requests.post(f"{BACKEND_URL}/predict", json={"features": features}, headers=headers, timeout=5)
        resp.raise_for_status()
        data = resp.json()
        st.success(f"Decision: **{data['decision']}** | Default Probability: **{data['default_probability']:.2%}** | Variant: `{data['model_variant']}`")
    except Exception as e:
        st.error(f"Backend request failed: {e}")
