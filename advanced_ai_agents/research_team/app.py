"""Streamlit UI for the research team.  Run:  streamlit run app.py"""
import streamlit as st

from team import MODEL, research

st.set_page_config(page_title="AI Research Team", page_icon="🧑‍🔬", layout="wide")
st.title("🧑‍🔬 Multi-Agent Research Team")
st.caption(f"Planner → Researcher → Writer ⇄ Critic · local model `{MODEL}`")

topic = st.text_input("Research topic", "Spring AI vs LangChain4j for Java developers in 2026")
revisions = st.slider("Max critic revisions", 0, 3, 2)

if st.button("Start research", type="primary"):
    left, right = st.columns([1, 2])
    with left:
        st.subheader("Team activity")
        feed = st.container(height=600)
    with right:
        st.subheader("Report")
        with st.spinner("The team is working... (a few minutes on a laptop)"):
            report = research(topic, log=lambda who, what: feed.markdown(f"**{who}**: {what}"),
                              max_revisions=revisions)
        st.markdown(report)
        st.download_button("Download report", report, file_name="report.md")
