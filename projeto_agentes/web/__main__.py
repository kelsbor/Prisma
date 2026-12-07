import os

import uvicorn


if __name__ == "__main__":
    uvicorn.run(
        "web.api:app",
        host="127.0.0.1",
        port=int(os.getenv("PRISMA_WEB_PORT", "8011")),
        access_log=False,
        log_level="warning",
    )
