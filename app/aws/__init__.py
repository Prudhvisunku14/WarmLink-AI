"""Phase 5C: AWS integration layer.

Everything in this package is optional. The local application (SQLite, cookie sessions, the standard-library HTTP server) imports
nothing from here and behaves exactly as before. Nothing in this package imports boto3 at import time; a client is created only when
a real AWS-backed object is constructed, which no test and no local run does.

What is real and what is a stand-in is stated in docs/aws-local-testing.md. In short: the DynamoDB table abstraction has an in-memory
implementation (`MemoryTable`) used by every test, and an AWS implementation (`DynamoTable`) whose request building is unit tested
but which has never been run against AWS.
"""
