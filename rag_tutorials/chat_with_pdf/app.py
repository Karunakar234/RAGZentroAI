"""Chat with your PDFs, fully local.  Run:  streamlit run app.py"""
import streamlit as st

from rag import EMBED_MODEL, MODEL, DocumentIndex, answer, load_document

st.set_page_config(page_title="Chat with PDF", page_icon="📄")
st.title("📄 Chat with your documents")
st.caption(f"Local RAG · chat `{MODEL}` · embeddings `{EMBED_MODEL}` · ChromaDB")


@st.cache_resource
def get_index() -> DocumentIndex:
    return DocumentIndex()  # persists to ./chroma_db, so documents survive restarts


index = get_index()

with st.sidebar:
    st.header("Documents")
    files = st.file_uploader("Add PDF / TXT / MD", type=["pdf", "txt", "md"], accept_multiple_files=True)
    if files and st.button("Index files"):
        for f in files:
            with st.spinner(f"Indexing {f.name}..."):
                n = index.add(f.name, load_document(f, f.name))
            st.success(f"{f.name}: {n} chunks")
    st.write("**Indexed:**", ", ".join(index.sources()) or "nothing yet")
    k = st.slider("Chunks to retrieve (k)", 1, 10, 4)
    show_sources = st.toggle("Show retrieved chunks", value=True)

st.session_state.setdefault("chat", [])
for role, text in st.session_state.chat:
    st.chat_message(role).markdown(text)

if q := st.chat_input("Ask about your documents"):
    st.chat_message("user").markdown(q)
    chunks = index.search(q, k=k)
    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            reply = answer(q, chunks)
        st.markdown(reply)
        if show_sources and chunks:
            with st.expander("Retrieved chunks"):
                for i, c in enumerate(chunks, 1):
                    st.markdown(f"**[{i}] {c.source} · page {c.page} · similarity {c.score:.2f}**")
                    st.caption(c.text)
    st.session_state.chat += [("user", q), ("assistant", reply)]
