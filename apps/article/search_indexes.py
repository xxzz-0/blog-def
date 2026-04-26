from haystack import indexes
from .models import Article


class ArticleIndex(indexes.SearchIndex, indexes.Indexable):
    # 必须定义一个名为 text 的字段作为主要搜索字段
    text = indexes.CharField(document=True, use_template=False)
    # 其他需要索引的字段
    title = indexes.CharField(model_attr='title')
    content = indexes.CharField(model_attr='content')
    tags = indexes.CharField(model_attr='tags')
    created_at = indexes.DateTimeField(model_attr='created_at')
    view_count = indexes.IntegerField(model_attr='view_count')
    
    def get_model(self):
        return Article
    
    def index_queryset(self, using=None):
        # 只索引已发布且未删除的文章
        return self.get_model().objects.filter(is_show=True, is_delete=False, is_audit=True)
    
    def prepare(self, obj):
        # 自定义准备方法，不使用模板文件
        prepared_data = super(ArticleIndex, self).prepare(obj)
        # 将标题、内容和标签合并到 text 字段中
        text = f"{obj.title} {obj.content} {obj.tags or ''}"
        prepared_data['text'] = text
        return prepared_data