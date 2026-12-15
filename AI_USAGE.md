# AI Usage Documentation

## Contributor: Gnaneswar Reddy — Milestones 6 and 7

### AI Tools Used
- Google Antigravity — AI-assisted code generation and implementation.
- ChatGPT — architecture guidance, debugging, integration assistance and testing.

### Areas of AI Assistance
- Digital Twin simulation architecture and expense-state modelling.
- Before-and-after expense projections and policy allowance calculations.
- FastAPI endpoint implementation.
- Streamlit dashboard and human reviewer interface.
- PostgreSQL read-only transaction protection.
- Automated test generation and debugging.
- Milestone 4 and Milestone 5 API adapter integration.

### AI-Generated Errors and Corrections

| Issue | Correction |
|---|---|
| Frozen exception dataclass caused a FrozenInstanceError. | Removed the frozen restriction from the custom exception class. |
| Before-and-after expense chart displayed stacked bars. | Disabled stacking to enable side-by-side comparison. |
| Extraction adapter used an inconsistent upload directory. | Aligned the adapter with the API upload directory. |
| Regression tests assumed M4/M5 adapters were unavailable. | Added explicit dependency overrides to preserve unavailable-service testing. |

### Human Verification
- Manually reviewed generated code and Git changes.
- Verified Streamlit dashboard functionality.
- Tested expense projections and policy-limit violations.
- Compared claim and bill counts and checksums before and after simulation to verify that these records remained unchanged.
- Executed PostgreSQL-backed simulation tests.
- Verified 182 passing regression tests with zero failures, one deselected dataset-presence test and one dependency deprecation warning.

### Current Limitations
- The Digital Twin currently uses a provisional compliance evaluator.
- Real M4/M5 adapter end-to-end verification remains pending.
- Full dataset-presence validation could not be completed locally.

AI assistance was used to accelerate development. Generated implementations were reviewed, tested and corrected by the contributor.