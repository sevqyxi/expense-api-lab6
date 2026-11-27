import grpc

from database import SessionLocal
from security import TokenError, user_from_token

BEARER_PREFIX = "Bearer "


def check_access(authorization, required_roles):
    # повертає (код, повідомлення) при відмові або None, якщо доступ дозволено
    if not authorization or not authorization.startswith(BEARER_PREFIX):
        return grpc.StatusCode.UNAUTHENTICATED, "Missing access token"
    token = authorization[len(BEARER_PREFIX):]
    with SessionLocal() as db:
        try:
            user = user_from_token(db, token)
        except TokenError as error:
            return grpc.StatusCode.UNAUTHENTICATED, error.message
        if user.role not in required_roles:
            return grpc.StatusCode.PERMISSION_DENIED, "Access denied: insufficient privileges"
    return None


class RBACServerInterceptor(grpc.ServerInterceptor):
    def __init__(self, method_roles_map):
        self.method_roles_map = method_roles_map

    def intercept_service(self, continuation, handler_call_details):
        handler = continuation(handler_call_details)
        required_roles = self.method_roles_map.get(handler_call_details.method, ())
        if handler is None or not required_roles:
            return handler

        # токен передається в metadata з ключем authorization
        metadata = dict(handler_call_details.invocation_metadata)
        authorization = metadata.get("authorization")

        # перевірка робиться під час самого виклику, а не тут: так вона потрапляє
        # всередину gRPC span (OTel-перехоплювач відкриває span лише під час виклику)
        # і запит до БД та відмова видно в тому самому трейсі (всі методи AuthService унарні)
        def checked(request, context):
            denied = check_access(authorization, required_roles)
            if denied is not None:
                code, message = denied
                context.abort(code, message)
            return handler.unary_unary(request, context)

        return grpc.unary_unary_rpc_method_handler(
            checked,
            request_deserializer=handler.request_deserializer,
            response_serializer=handler.response_serializer,
        )
