import logging
import time

from django.utils.deprecation import MiddlewareMixin

logger = logging.getLogger("django.request")


class DatabasePerformanceMiddleware(MiddlewareMixin):
    """Log slow database operations"""

    def process_request(self, request):
        request._db_start_time = time.time()
        return None

    def process_response(self, request, response):
        if hasattr(request, "_db_start_time"):
            duration = time.time() - request._db_start_time

            # Log slow requests (>1 second)
            if duration > 1.0:
                logger.warning("Slow request:  %s took %.2fs", request.path, duration)

        return response
