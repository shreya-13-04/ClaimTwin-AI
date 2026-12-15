# API Reference

Base URL: http://localhost:8000

## Verified Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | /health | Service health |
| GET | /version | Version information |
| POST | /api/v1/claims | Submit claim |
| GET | /api/v1/claims/{claim_id} | Retrieve claim and audit details |
| POST | /api/v1/claims/{claim_id}/extract | Extract receipt evidence |
| POST | /api/v1/claims/{claim_id}/evaluate | Evaluate compliance |

The application also provides employee twin, simulation,
dashboard and reviewer endpoints.

The complete generated API schemas, request examples,
response models and endpoint definitions are available
at http://localhost:8000/docs.
