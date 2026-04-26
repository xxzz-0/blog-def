from rest_framework.viewsets import ModelViewSet
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.response import Response
from rest_framework import status
from rest_framework.decorators import action
from .models import Image
from .serializers import ImageSerializer
import logging

logger = logging.getLogger('apps.file')


class ImageViewSet(ModelViewSet):
    """图片管理视图集"""
    queryset = Image.objects.filter(is_delete=False)
    serializer_class = ImageSerializer
    permission_classes = [IsAdminUser]
    http_method_names = ['get', 'post', 'delete']

    def get_queryset(self):
        """支持按分类和搜索过滤"""
        queryset = super().get_queryset()
        
        # 按分类过滤
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category=category)
        
        # 按名称搜索
        search = self.request.query_params.get('search')
        if search:
            queryset = queryset.filter(name__icontains=search)
        
        return queryset

    def create(self, request, *args, **kwargs):
        """创建图片记录"""
        serializer = self.get_serializer(data=request.data, context={'request': request})
        if serializer.is_valid():
            serializer.save()
            return Response({
                'code': 200,
                'msg': '图片上传成功',
                'data': serializer.data
            }, status=status.HTTP_201_CREATED)
        return Response({
            'code': 400,
            'msg': '图片上传失败',
            'data': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def list(self, request, *args, **kwargs):
        """获取图片列表"""
        queryset = self.get_queryset()
        serializer = self.get_serializer(queryset, many=True, context={'request': request})
        return Response({
            'code': 200,
            'msg': '获取图片列表成功',
            'data': serializer.data
        })

    def retrieve(self, request, *args, **kwargs):
        """获取图片详情"""
        instance = self.get_object()
        serializer = self.get_serializer(instance, context={'request': request})
        return Response({
            'code': 200,
            'msg': '获取图片详情成功',
            'data': serializer.data
        })

    def destroy(self, request, *args, **kwargs):
        """删除图片"""
        instance = self.get_object()
        instance.is_delete = True
        instance.save()
        return Response({
            'code': 200,
            'msg': '图片删除成功',
            'data': None
        })

    @action(detail=False, methods=['post'])
    def batch_delete(self, request):
        """批量删除图片"""
        ids = request.data.get('ids', [])
        if not ids:
            return Response({
                'code': 400,
                'msg': '请选择要删除的图片',
                'data': None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        Image.objects.filter(id__in=ids).update(is_delete=True)
        return Response({
            'code': 200,
            'msg': '批量删除成功',
            'data': None
        })