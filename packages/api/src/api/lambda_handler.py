"""The Lambda entry point: `api.lambda_handler.handler`.

Mangum turns API Gateway's HTTP API event (payload 2.0) into an ASGI request and puts the
event itself in the scope as `aws.event`, where api.identity reads the verified claims.
Lifespan is off: the app has no startup or shutdown hooks, and its clients are built lazily
on first use and kept for the life of the execution environment.
"""

import logging

from mangum import Mangum

from api.app import app

# Python's root logger drops INFO, and Lambda keeps that default. The app's allow and deny
# lines are INFO, so without this only its warnings would reach CloudWatch.
logging.getLogger("api").setLevel(logging.INFO)

handler = Mangum(app, lifespan="off")
