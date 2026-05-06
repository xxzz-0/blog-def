from haystack import indexes
from .models import Article


class ArticleIndex(indexes.SearchIndex, indexes.Indexable):
    text = indexes.CharField(document=True, use_template=False)
    title = indexes.CharField(model_attr='title')
    content = indexes.CharField(model_attr='content')
    tags = indexes.CharField(model_attr='tags')
    created_at = indexes.DateTimeField(model_attr='created_at')
    view_count = indexes.IntegerField(model_attr='view_count')
    
    def get_model(self):
        return Article
    
    def index_queryset(self, using=None):
        return self.get_model().objects.filter(is_show=True, is_delete=False, is_audit=True, is_private=False)
    
    def prepare(self, obj):
        prepared_data = super(ArticleIndex, self).prepare(obj)
        text = f"{obj.title} {obj.content} {obj.tags or ''}"
        prepared_data['text'] = text
        return prepared_data
