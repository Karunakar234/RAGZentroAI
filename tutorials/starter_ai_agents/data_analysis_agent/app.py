"""Streamlit UI for the data analysis agent.  Run:  streamlit run app.py"""
import os

import streamlit as st

from agent import MODEL, ask, load_table

st.set_page_config(page_title="Data Analysis Agent", page_icon="📊")
st.title("📊 Data Analysis Agent")
st.caption(f"Ask questions about a CSV/Excel file · local model `{MODEL}`")

uploaded = st.file_uploader("Upload CSV or Excel", type=["csv", "xlsx", "xls"])
if uploaded:
    df = load_table(uploaded, uploaded.name)
    source = uploaded.name
else:
    sample = os.path.join(os.path.dirname(__file__), "sample_sales.csv")
    df = load_table(sample, "sample_sales.csv")
    source = "sample_sales.csv (sample)"

# Reset the conversation when the file changes.
if st.session_state.get("source") != source:
    st.session_state.source = source
    st.session_state.history = None
    st.session_state.chat = []

st.write(f"**{source}**: {len(df)} rows × {len(df.columns)} columns")
st.dataframe(df.head(10), width="stretch")

for role, text in st.session_state.chat:
    st.chat_message(role).markdown(text)

if question := st.chat_input("e.g. Which product sold the most units in the West region?"):
    st.chat_message("user").markdown(question)
    with st.chat_message("assistant"):
        steps = st.expander("Tool calls", expanded=False)
        answer, st.session_state.history = ask(
            df, question, st.session_state.history,
            on_tool_call=lambda n, a, r: steps.code(f"{n}({a})\n→ {r[:500]}"),
        )
        st.markdown(answer)
    st.session_state.chat += [("user", question), ("assistant", answer)]
