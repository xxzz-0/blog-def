from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

# 自定义分页器（可选，也可直接用默认）
class ArticlePagination(PageNumberPagination):
    """文章列表分页配置"""
    page_size = 10  # 每页默认条数
    page_size_query_param = 'page_size'  # 允许前端自定义每页条数
    max_page_size = 100  # 最大每页条数限制
    page_query_param = 'page'  # 页码参数名（默认page）

# 2. 自定义分页类（适配评论场景）
class CommentPagination(PageNumberPagination):
    """评论分页配置：生产级优化"""
    # 分页参数名（前端传参：?page=1&page_size=10）
    page_query_param = 'page'
    page_size_query_param = 'page_size'
    # 默认每页条数
    page_size = 20
    # 最大每页条数（防止前端传超大page_size压垮数据库）
    max_page_size = 100
    # 空数据返回格式（统一响应结构）
    def get_paginated_response(self, data):
        return Response({
            'count': self.page.paginator.count,  # 总条数
            'next': self.get_next_link(),        # 下一页链接
            'previous': self.get_previous_link(),# 上一页链接
            'results': data                      # 分页数据
        })


# 3. 可选：精简分页（无总数，提升性能）- 适合大数据量场景
class CommentLimitOffsetPagination(PageNumberPagination):
    page_query_param = 'page'
    page_size_query_param = 'page_size'
    page_size = 20
    max_page_size = 100
    # 不返回总条数（避免count(*)性能问题）
    def get_paginated_response(self, data):
        return Response({
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'results': data
        })
