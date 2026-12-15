"""Private production staging boundary; all application routes remain closed.

This boundary is deliberately not an activation switch. It must be replaced by
reviewed production routing only after the launch blockers are closed.
"""
def application(environ, start_response):
    if environ.get('PATH_INFO') == '/healthz' and environ.get('REQUEST_METHOD') == 'GET':
        start_response('200 OK', [('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
        return [b'production staging boundary active; purchasing disabled\n']
    start_response('503 Service Unavailable', [('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
    return [b'Purchasing is not available.\n']
