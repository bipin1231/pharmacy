// Same-origin by default: Django serves this app and the API, so no CORS setup is needed.
export const API_BASE = "/api/v1";

// Mirrors LOW_STOCK_THRESHOLD in apps/medicines/filters.py and the "expiring_within_days=30" convention.
export const LOW_STOCK = 10;
export const EXPIRY_SOON_DAYS = 30;

// Shows the seeded demo logins on the sign-in screen. Set to false for a real deployment.
export const SHOW_DEMO_HINT = true;
