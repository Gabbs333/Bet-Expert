# Extraction & UI Confirmation Issues

## 1. UI Grid Inconsistency (Streamlit)
- **Problem**: Streamlit's `st.columns` and widget-per-cell approach create highly fragmented, non-aligned UI for matrices.
- **Visual Failure**: The selection text is disconnected from its odds; the matrix rows are not visually aligned across columns.
- **Interaction Failure**: `st.number_input` is too heavy; requires inline text-entry optimized for data entry.
- **Conclusion**: Streamlit is insufficient for the required density of sports betting matrices.

## 2. Extraction Pipeline
- Current parser (Llama 3.2 11B) correctly identifies the grid structure (`SECTION`, `COLUMNS`, `Row label`).
- The parser correctly identifies the mapping `Cell(Row_Label, Col_Header) → Cote`.
- **Next Step**: The UI needs a true `GridDataGrid` component (React/TanStack Table) to display this as a native matrix where users can edit cell values directly in a dense, aligned view.
