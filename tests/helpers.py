def error_code(response):
    """Machine-readable code from the project's error envelope."""
    return response.json()["error"]["code"]
