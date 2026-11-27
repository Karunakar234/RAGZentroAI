"""Streamlit UI for the travel agent.  Run:  streamlit run app.py"""
import streamlit as st

from agent import MODEL, plan_trip

st.set_page_config(page_title="AI Travel Agent", page_icon="✈️")
st.title("✈️ AI Travel Agent")
st.caption(f"Runs locally on Ollama · model: `{MODEL}`")

with st.form("trip"):
    destination = st.text_input("Destination", "Lisbon, Portugal")
    col1, col2 = st.columns(2)
    days = col1.number_input("Days", min_value=1, max_value=14, value=3)
    month = col2.selectbox("Month", ["January", "February", "March", "April", "May", "June", "July",
                                     "August", "September", "October", "November", "December"])
    budget = st.select_slider("Budget", ["budget", "mid-range", "luxury"], value="mid-range")
    interests = st.text_input("Interests", "food, history, walkable neighborhoods")
    submitted = st.form_submit_button("Plan my trip")

if submitted:
    with st.status("Researching your trip...", expanded=True) as status:
        def show(name, args, result):
            st.write(f"🔎 **{name}**: `{args.get('query', args)}`")

        itinerary = plan_trip(destination, int(days), month, budget, interests, on_tool_call=show)
        status.update(label="Done!", state="complete", expanded=False)

    st.markdown(itinerary)
    st.download_button("Download as Markdown", itinerary, file_name="itinerary.md")
