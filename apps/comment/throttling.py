from rest_framework.throttling import UserRateThrottle

class CommentCreateThrottle(UserRateThrottle):
    scope = "comment_create"  # 必须和settings中的'comment_create'一致

class CommentLikeThrottle(UserRateThrottle):
    scope = "comment_like"    # 必须和settings中的'comment_like'一致