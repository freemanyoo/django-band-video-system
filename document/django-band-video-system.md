# Django 기반 네이버 밴드 강의 영상 자동 다운로드 & AI 요약 시스템 기획서

## 🎯 프로젝트 개요

### 시스템 아키텍처
```
[Synology NAS Docker] → [Django Web App + Celery] → [밴드 크롤링] → [yt-dlp 다운로드]
                                    ↓
[PostgreSQL/SQLite] ← [중복 방지 DB] ← [날짜별 파일 저장]
                                    ↓
[AI 요약 엔진] ← [GPT/Perplexity/Claude API 또는 MacBook Ollama]
                                    ↓
[Plex 연동] ← [웹 뷰어] ← [Django Admin + 커스텀 UI]
```

### 핵심 기술 스택
- **백엔드**: Django 4.2+ + Django REST Framework
- **비동기 처리**: Celery + Redis
- **데이터베이스**: PostgreSQL (또는 SQLite)
- **웹 크롤링**: requests + BeautifulSoup4
- **동영상 다운로드**: yt-dlp
- **AI 요약**: OpenAI/Perplexity/Claude API 또는 Ollama (선택형)
- **스케줄링**: Celery Beat
- **프론트엔드**: Django Templates + Bootstrap 5 + HTMX
- **컨테이너**: Docker + docker-compose

---

## 🏗️ Django 프로젝트 구조

### 프로젝트 디렉토리 구조
```
band_downloader_project/
├── manage.py
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env
├── band_downloader/                 # 메인 프로젝트
│   ├── __init__.py
│   ├── settings.py
│   ├── urls.py
│   ├── wsgi.py
│   └── celery.py
├── apps/
│   ├── core/                        # 공통 기능
│   │   ├── models.py
│   │   ├── utils.py
│   │   └── management/commands/
│   ├── downloader/                  # 다운로드 관련
│   │   ├── models.py               # Video, DownloadHistory 모델
│   │   ├── views.py               # 다운로드 API
│   │   ├── tasks.py               # Celery 태스크
│   │   ├── services.py            # 비즈니스 로직
│   │   └── serializers.py         # DRF 시리얼라이저
│   ├── summarizer/                  # AI 요약 관련
│   │   ├── models.py               # Summary 모델
│   │   ├── services.py             # AI 요약 서비스
│   │   ├── tasks.py               # 요약 Celery 태스크
│   │   └── adapters.py            # OpenAI/Ollama 어댑터
│   ├── crawler/                     # 밴드 크롤링
│   │   ├── models.py               # BandPost 모델
│   │   ├── services.py             # 크롤링 로직
│   │   └── tasks.py               # 크롤링 태스크
│   └── web_viewer/                  # 웹 뷰어
│       ├── models.py
│       ├── views.py
│       ├── urls.py
│       └── templates/
├── static/                          # 정적 파일
├── media/                           # 업로드 파일
└── templates/                       # 전역 템플릿
```

---

## 💾 Django 모델 설계

### apps/core/models.py
```python
from django.db import models
from django.contrib.auth.models import User
import uuid

class TimeStampedModel(models.Model):
    """공통 타임스탬프 모델"""
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        abstract = True

class Configuration(models.Model):
    """시스템 설정 모델"""
    key = models.CharField(max_length=100, unique=True)
    value = models.TextField()
    description = models.CharField(max_length=200, blank=True)
    
    def __str__(self):
        return f"{self.key}: {self.value}"
```

### apps/crawler/models.py
```python
from django.db import models
from apps.core.models import TimeStampedModel

class BandGroup(models.Model):
    """밴드 그룹 모델"""
    band_id = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    last_crawled_at = models.DateTimeField(null=True, blank=True)
    
    def __str__(self):
        return f"{self.name} ({self.band_id})"

class BandPost(TimeStampedModel):
    """밴드 게시물 모델"""
    post_id = models.CharField(max_length=50, unique=True)
    band_group = models.ForeignKey(BandGroup, on_delete=models.CASCADE)
    title = models.CharField(max_length=500)
    content = models.TextField()
    author = models.CharField(max_length=100)
    post_date = models.DateTimeField()
    video_urls = models.JSONField(default=list)  # 영상 URL 목록
    is_processed = models.BooleanField(default=False)
    
    class Meta:
        ordering = ['-post_date']
    
    def __str__(self):
        return f"{self.title} by {self.author}"
```

### apps/downloader/models.py
```python
from django.db import models
from apps.core.models import TimeStampedModel
import os

class Video(TimeStampedModel):
    """영상 모델"""
    STATUS_CHOICES = [
        ('pending', '대기중'),
        ('downloading', '다운로드중'),
        ('completed', '완료'),
        ('failed', '실패'),
        ('summarizing', '요약중'),
        ('summary_completed', '요약완료'),
    ]
    
    video_id = models.CharField(max_length=100, unique=True)  # YouTube ID
    title = models.CharField(max_length=500)
    uploader = models.CharField(max_length=200)
    upload_date = models.DateField()
    duration = models.IntegerField(null=True, blank=True)  # 초 단위
    thumbnail_url = models.URLField(max_length=500, blank=True)
    
    # 파일 경로
    file_path = models.CharField(max_length=1000, blank=True)
    subtitle_path = models.CharField(max_length=1000, blank=True)
    
    # 다운로드 정보
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    file_size = models.BigIntegerField(null=True, blank=True)  # bytes
    download_date = models.DateTimeField(null=True, blank=True)
    
    # 메타데이터
    metadata = models.JSONField(default=dict)
    error_message = models.TextField(blank=True)
    
    # 관련 게시물
    band_post = models.ForeignKey('crawler.BandPost', on_delete=models.CASCADE)
    
    class Meta:
        ordering = ['-upload_date', '-created_at']
    
    def __str__(self):
        return f"{self.title} ({self.video_id})"
    
    @property
    def file_exists(self):
        return self.file_path and os.path.exists(self.file_path)
    
    @property
    def formatted_file_size(self):
        if not self.file_size:
            return "Unknown"
        
        for unit in ['B', 'KB', 'MB', 'GB']:
            if self.file_size < 1024:
                return f"{self.file_size:.1f} {unit}"
            self.file_size /= 1024
        return f"{self.file_size:.1f} TB"
```

### apps/summarizer/models.py
```python
from django.db import models
from apps.core.models import TimeStampedModel

class Summary(TimeStampedModel):
    """AI 요약 모델"""
    SUMMARY_ENGINE_CHOICES = [
        ('openai', 'OpenAI GPT'),
        ('perplexity', 'Perplexity AI'),
        ('claude', 'Claude AI'),
        ('ollama', 'Ollama (Local)'),
    ]
    
    video = models.OneToOneField('downloader.Video', on_delete=models.CASCADE)
    engine = models.CharField(max_length=20, choices=SUMMARY_ENGINE_CHOICES)
    
    # 요약 내용
    summary_short = models.TextField()  # 짧은 요약 (3-5줄)
    summary_detailed = models.TextField()  # 상세 요약
    key_points = models.JSONField(default=list)  # 핵심 포인트들
    topics = models.JSONField(default=list)  # 주요 주제들
    
    # AI 메타데이터
    model_name = models.CharField(max_length=100)
    tokens_used = models.IntegerField(null=True, blank=True)
    processing_time = models.FloatField(null=True, blank=True)  # 초 단위
    confidence_score = models.FloatField(null=True, blank=True)
    
    # 추가 분석 결과
    sentiment = models.CharField(max_length=20, blank=True)  # positive/neutral/negative
    difficulty_level = models.CharField(max_length=20, blank=True)  # beginner/intermediate/advanced
    estimated_reading_time = models.IntegerField(null=True, blank=True)  # 분 단위
    
    class Meta:
        ordering = ['-created_at']
    
    def __str__(self):
        return f"Summary of {self.video.title} ({self.engine})"
```

---

## ⚙️ Django 서비스 레이어 설계

### apps/crawler/services.py
```python
import requests
from bs4 import BeautifulSoup
import time
from typing import List, Dict
from django.conf import settings
from .models import BandGroup, BandPost

class BandCrawlerService:
    """밴드 크롤링 서비스"""
    
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        })
        self.load_cookies()
    
    def load_cookies(self):
        """저장된 쿠키 로드"""
        # 암호화된 쿠키 파일에서 세션 복원
        pass
    
    def crawl_band_posts(self, band_group: BandGroup, limit: int = 50) -> List[Dict]:
        """밴드 게시물 크롤링"""
        posts = []
        
        try:
            url = f"https://band.us/band/{band_group.band_id}"
            response = self.session.get(url, timeout=30)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # 게시물 파싱 로직
            post_elements = soup.find_all('div', class_='postItem')
            
            for element in post_elements[:limit]:
                post_data = self._parse_post_element(element, band_group)
                if post_data and post_data.get('video_urls'):
                    posts.append(post_data)
                
                time.sleep(1)  # 요청 간 지연
            
        except Exception as e:
            print(f"크롤링 에러: {e}")
        
        return posts
    
    def _parse_post_element(self, element, band_group) -> Dict:
        """게시물 요소 파싱"""
        try:
            # 게시물 ID 추출
            post_id = element.get('data-post-id')
            if not post_id:
                return None
            
            # 제목과 내용
            title_elem = element.find('div', class_='title')
            title = title_elem.get_text(strip=True) if title_elem else "제목 없음"
            
            content_elem = element.find('div', class_='content')
            content = content_elem.get_text(strip=True) if content_elem else ""
            
            # 작성자
            author_elem = element.find('span', class_='author')
            author = author_elem.get_text(strip=True) if author_elem else "익명"
            
            # 영상 URL 추출
            video_urls = self._extract_video_urls(element)
            
            return {
                'post_id': post_id,
                'band_group': band_group,
                'title': title,
                'content': content,
                'author': author,
                'video_urls': video_urls,
            }
            
        except Exception as e:
            print(f"게시물 파싱 에러: {e}")
            return None
    
    def _extract_video_urls(self, element) -> List[str]:
        """게시물에서 영상 URL 추출"""
        urls = []
        
        # YouTube 링크 찾기
        youtube_links = element.find_all('a', href=True)
        for link in youtube_links:
            href = link['href']
            if 'youtube.com/watch' in href or 'youtu.be/' in href:
                urls.append(href)
        
        # 임베드 영상 찾기
        iframes = element.find_all('iframe', src=True)
        for iframe in iframes:
            src = iframe['src']
            if 'youtube.com/embed' in src:
                # 임베드 URL을 일반 URL로 변환
                video_id = src.split('/embed/')[-1].split('?')[0]
                urls.append(f"https://www.youtube.com/watch?v={video_id}")
        
        return list(set(urls))  # 중복 제거
```

### apps/downloader/services.py
```python
import yt_dlp
import os
from pathlib import Path
from typing import Dict, Optional
from django.conf import settings
from .models import Video

class VideoDownloaderService:
    """영상 다운로드 서비스"""
    
    def __init__(self):
        self.download_base_path = settings.MEDIA_ROOT / 'lectures'
    
    def download_video(self, video: Video) -> Dict:
        """영상 다운로드 실행"""
        try:
            # 날짜별 디렉토리 생성
            date_str = video.upload_date.strftime('%Y-%m-%d')
            download_dir = self.download_base_path / date_str
            download_dir.mkdir(parents=True, exist_ok=True)
            
            # yt-dlp 설정
            ydl_opts = {
                'outtmpl': str(download_dir / f'{video.title}_{video.video_id}.%(ext)s'),
                'format': 'best[height<=1080]/best',
                'writesubtitles': True,
                'writeautomaticsub': True,
                'subtitleslangs': ['ko', 'en'],
                'ignoreerrors': True,
                'no_warnings': True,
            }
            
            # 다운로드 실행
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(video.video_url, download=True)
                
                # 파일 경로 저장
                video.file_path = ydl.prepare_filename(info)
                video.file_size = os.path.getsize(video.file_path)
                video.metadata = {
                    'duration': info.get('duration'),
                    'view_count': info.get('view_count'),
                    'like_count': info.get('like_count'),
                }
                
                # 자막 파일 경로 찾기
                subtitle_path = video.file_path.replace('.mp4', '.ko.srt')
                if os.path.exists(subtitle_path):
                    video.subtitle_path = subtitle_path
                
                video.status = 'completed'
                video.save()
                
                return {'success': True, 'file_path': video.file_path}
                
        except Exception as e:
            video.status = 'failed'
            video.error_message = str(e)
            video.save()
            return {'success': False, 'error': str(e)}
    
    def get_video_info(self, url: str) -> Optional[Dict]:
        """영상 정보 추출"""
        try:
            ydl_opts = {'quiet': True, 'no_warnings': True}
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                
                return {
                    'video_id': info.get('id'),
                    'title': info.get('title'),
                    'uploader': info.get('uploader'),
                    'upload_date': info.get('upload_date'),
                    'duration': info.get('duration'),
                    'thumbnail': info.get('thumbnail'),
                    'description': info.get('description'),
                }
                
        except Exception as e:
            print(f"영상 정보 추출 에러: {e}")
            return None
```

### apps/summarizer/services.py
```python
from typing import Dict, Optional
from django.conf import settings
import openai
import anthropic
import requests
from .models import Summary

class AISummarizerService:
    """AI 요약 서비스"""
    
    def __init__(self, engine: str = 'openai'):
        self.engine = engine
        self.setup_client()
    
    def setup_client(self):
        """AI 클라이언트 설정"""
        if self.engine == 'openai':
            self.client = openai.OpenAI(api_key=settings.OPENAI_API_KEY)
        elif self.engine == 'claude':
            self.client = anthropic.Anthropic(api_key=settings.CLAUDE_API_KEY)
        elif self.engine == 'perplexity':
            self.client = openai.OpenAI(
                api_key=settings.PERPLEXITY_API_KEY,
                base_url="https://api.perplexity.ai"
            )
        elif self.engine == 'ollama':
            self.base_url = settings.OLLAMA_BASE_URL
    
    def create_summary(self, video, subtitle_text: str) -> Optional[Summary]:
        """영상 요약 생성"""
        try:
            # 기존 요약 확인
            if hasattr(video, 'summary'):
                return video.summary
            
            # AI 엔진별 요약 생성
            if self.engine == 'ollama':
                summary_data = self._summarize_with_ollama(subtitle_text, video.title)
            else:
                summary_data = self._summarize_with_api(subtitle_text, video.title)
            
            if not summary_data:
                return None
            
            # Summary 객체 생성
            summary = Summary.objects.create(
                video=video,
                engine=self.engine,
                summary_short=summary_data['short'],
                summary_detailed=summary_data['detailed'],
                key_points=summary_data.get('key_points', []),
                topics=summary_data.get('topics', []),
                model_name=summary_data.get('model_name', ''),
                tokens_used=summary_data.get('tokens_used'),
                processing_time=summary_data.get('processing_time'),
            )
            
            return summary
            
        except Exception as e:
            print(f"요약 생성 에러: {e}")
            return None
    
    def _summarize_with_api(self, text: str, title: str) -> Optional[Dict]:
        """API 기반 요약 (OpenAI/Claude/Perplexity)"""
        try:
            prompt = f"""
다음은 "{title}" 강의의 자막 텍스트입니다. 이를 바탕으로 다음 형식으로 요약해주세요:

1. 짧은 요약 (3-5줄): 강의의 핵심 내용을 간단히 요약
2. 상세 요약 (10-15줄): 강의의 주요 내용을 체계적으로 정리
3. 핵심 포인트 (5-7개): 중요한 학습 포인트들을 목록으로 정리
4. 주요 주제 (3-5개): 강의에서 다루는 주요 주제들

자막 텍스트:
{text[:4000]}  # 토큰 제한 고려

응답은 JSON 형식으로 해주세요.
"""
            
            if self.engine in ['openai', 'perplexity']:
                response = self.client.chat.completions.create(
                    model="gpt-4" if self.engine == 'openai' else "llama-3.1-sonar-small-128k-online",
                    messages=[
                        {"role": "system", "content": "당신은 강의 요약 전문가입니다."},
                        {"role": "user", "content": prompt}
                    ],
                    max_tokens=1500,
                    temperature=0.3
                )
                content = response.choices[0].message.content
                
            elif self.engine == 'claude':
                response = self.client.messages.create(
                    model="claude-3-sonnet-20240229",
                    max_tokens=1500,
                    messages=[{"role": "user", "content": prompt}]
                )
                content = response.content[0].text
            
            # JSON 파싱 및 반환
            import json
            try:
                result = json.loads(content)
                return {
                    'short': result.get('짧은_요약', ''),
                    'detailed': result.get('상세_요약', ''),
                    'key_points': result.get('핵심_포인트', []),
                    'topics': result.get('주요_주제', []),
                    'model_name': "gpt-4" if self.engine == 'openai' else self.engine,
                    'tokens_used': response.usage.total_tokens if hasattr(response, 'usage') else None
                }
            except json.JSONDecodeError:
                # JSON 파싱 실패 시 텍스트 그대로 사용
                return {
                    'short': content[:200],
                    'detailed': content,
                    'key_points': [],
                    'topics': [],
                    'model_name': self.engine
                }
                
        except Exception as e:
            print(f"API 요약 에러: {e}")
            return None
    
    def _summarize_with_ollama(self, text: str, title: str) -> Optional[Dict]:
        """Ollama 로컬 요약"""
        try:
            prompt = f"다음 강의 '{title}'의 자막을 3-5줄로 요약해주세요:\n\n{text[:4000]}"
            
            data = {
                'model': 'llama3.2:8b',
                'prompt': prompt,
                'stream': False,
                'options': {'temperature': 0.3, 'max_tokens': 500}
            }
            
            response = requests.post(
                f"{self.base_url}/api/generate",
                json=data,
                timeout=120
            )
            
            if response.status_code == 200:
                result = response.json()
                summary_text = result.get('response', '')
                
                return {
                    'short': summary_text[:200],
                    'detailed': summary_text,
                    'key_points': [],
                    'topics': [],
                    'model_name': 'llama3.2:8b'
                }
            
        except Exception as e:
            print(f"Ollama 요약 에러: {e}")
        
        return None
```

---

## 🔄 Celery 태스크 설계

### apps/downloader/tasks.py
```python
from celery import shared_task
from django.utils import timezone
from .models import Video
from .services import VideoDownloaderService
from apps.crawler.models import BandGroup
from apps.crawler.services import BandCrawlerService

@shared_task(bind=True, max_retries=3)
def daily_crawl_and_download(self):
    """일일 크롤링 및 다운로드 태스크"""
    try:
        crawler = BandCrawlerService()
        downloader = VideoDownloaderService()
        
        # 활성 밴드 그룹들 조회
        active_bands = BandGroup.objects.filter(is_active=True)
        
        for band in active_bands:
            print(f"크롤링 시작: {band.name}")
            
            # 신규 게시물 크롤링
            posts = crawler.crawl_band_posts(band, limit=20)
            
            for post_data in posts:
                # 게시물 저장 또는 업데이트
                post, created = BandPost.objects.get_or_create(
                    post_id=post_data['post_id'],
                    defaults=post_data
                )
                
                if created:
                    print(f"신규 게시물: {post.title}")
                    
                    # 영상 URL 처리
                    for video_url in post.video_urls:
                        # 영상 정보 추출
                        video_info = downloader.get_video_info(video_url)
                        if not video_info:
                            continue
                        
                        # 중복 확인
                        if Video.objects.filter(video_id=video_info['video_id']).exists():
                            print(f"이미 존재하는 영상: {video_info['video_id']}")
                            continue
                        
                        # Video 객체 생성
                        video = Video.objects.create(
                            video_id=video_info['video_id'],
                            title=video_info['title'],
                            uploader=video_info['uploader'],
                            upload_date=timezone.datetime.strptime(
                                video_info['upload_date'], '%Y%m%d'
                            ).date(),
                            duration=video_info.get('duration'),
                            thumbnail_url=video_info.get('thumbnail', ''),
                            band_post=post,
                            metadata=video_info
                        )
                        
                        # 다운로드 태스크 큐에 추가
                        download_video.delay(video.id)
            
            # 마지막 크롤링 시간 업데이트
            band.last_crawled_at = timezone.now()
            band.save()
    
    except Exception as e:
        print(f"일일 크롤링 태스크 에러: {e}")
        self.retry(countdown=300, exc=e)  # 5분 후 재시도

@shared_task(bind=True, max_retries=2)
def download_video(self, video_id):
    """개별 영상 다운로드 태스크"""
    try:
        video = Video.objects.get(id=video_id)
        video.status = 'downloading'
        video.save()
        
        downloader = VideoDownloaderService()
        result = downloader.download_video(video)
        
        if result['success']:
            print(f"다운로드 완료: {video.title}")
            video.download_date = timezone.now()
            video.save()
            
            # 요약 태스크 큐에 추가
            from apps.summarizer.tasks import create_video_summary
            create_video_summary.delay(video.id)
        else:
            print(f"다운로드 실패: {video.title} - {result['error']}")
    
    except Exception as e:
        print(f"다운로드 태스크 에러: {e}")
        self.retry(countdown=180, exc=e)
```

### apps/summarizer/tasks.py
```python
from celery import shared_task
from django.conf import settings
from .models import Summary
from .services import AISummarizerService
from apps.downloader.models import Video
import os

@shared_task(bind=True, max_retries=2)
def create_video_summary(self, video_id):
    """영상 요약 생성 태스크"""
    try:
        video = Video.objects.get(id=video_id)
        
        # 이미 요약이 있다면 스킵
        if hasattr(video, 'summary'):
            return f"이미 요약 존재: {video.title}"
        
        # 자막 파일 확인
        if not video.subtitle_path or not os.path.exists(video.subtitle_path):
            print(f"자막 파일 없음: {video.title}")
            return
        
        # 자막 텍스트 읽기
        with open(video.subtitle_path, 'r', encoding='utf-8') as f:
            subtitle_content = f.read()
        
        # 자막에서 텍스트만 추출 (SRT 형식 파싱)
        subtitle_text = extract_text_from_srt(subtitle_content)
        
        if len(subtitle_text.strip()) < 100:
            print(f"자막 텍스트 부족: {video.title}")
            return
        
        video.status = 'summarizing'
        video.save()
        
        # AI 요약 서비스 초기화
        engine = settings.SUMMARY_ENGINE  # 환경변수에서 설정
        summarizer = AISummarizerService(engine=engine)
        
        # 요약 생성
        summary = summarizer.create_summary(video, subtitle_text)
        
        if summary:
            video.status = 'summary_completed'
            print(f"요약 완료: {video.title}")
        else:
            video.status = 'completed'  # 요약 실패해도 다운로드는 완료
            print(f"요약 실패: {video.title}")
        
        video.save()
        
    except Exception as e:
        print(f"요약 태스크 에러: {e}")
        self.retry(countdown=300, exc=e)

def extract_text_from_srt(srt_content: str) -> str:
    """SRT 자막 파일에서 텍스트만 추출"""
    lines = srt_content.split('\n')
    text_lines = []
    
    for line in lines:
        line = line.strip()
        # 숫자 라인이나 시간 라인 건너뛰기
        if line.isdigit() or '-->' in line or not line:
            continue
        text_lines.append(line)
    
    return ' '.join(text_lines)
```

---

## 🌐 Django 뷰 및 API 설계

### apps/web_viewer/views.py
```python
from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.views.generic import ListView, DetailView
from django.db.models import Q, Count
from rest_framework import viewsets, filters
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.downloader.models import Video
from apps.summarizer.models import Summary
from .serializers import VideoSerializer, SummarySerializer

class VideoListView(ListView):
    """영상 목록 뷰"""
    model = Video
    template_name = 'web_viewer/video_list.html'
    context_object_name = 'videos'
    paginate_by = 20
    
    def get_queryset(self):
        queryset = Video.objects.filter(status='summary_completed').select_related('band_post', 'summary')
        
        # 검색 기능
        search_query = self.request.GET.get('search')
        if search_query:
            queryset = queryset.filter(
                Q(title__icontains=search_query) |
                Q(uploader__icontains=search_query) |
                Q(summary__summary_short__icontains=search_query)
            )
        
        # 날짜 필터링
        date_filter = self.request.GET.get('date')
        if date_filter:
            queryset = queryset.filter(upload_date=date_filter)
        
        return queryset.order_by('-upload_date')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total_videos'] = Video.objects.filter(status='summary_completed').count()
        context['recent_dates'] = Video.objects.filter(
            status='summary_completed'
        ).values_list('upload_date', flat=True).distinct().order_by('-upload_date')[:30]
        return context

class VideoDetailView(DetailView):
    """영상 상세 뷰"""
    model = Video
    template_name = 'web_viewer/video_detail.html'
    context_object_name = 'video'
    slug_field = 'video_id'
    slug_url_kwarg = 'video_id'
    
    def get_queryset(self):
        return Video.objects.filter(status='summary_completed').select_related('summary', 'band_post')

# API ViewSets
class VideoViewSet(viewsets.ReadOnlyModelViewSet):
    """영상 API ViewSet"""
    queryset = Video.objects.filter(status='summary_completed').select_related('summary')
    serializer_class = VideoSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'uploader', 'summary__summary_short']
    ordering_fields = ['upload_date', 'created_at', 'duration']
    ordering = ['-upload_date']

@api_view(['GET'])
def dashboard_stats(request):
    """대시보드 통계 API"""
    stats = {
        'total_videos': Video.objects.filter(status='summary_completed').count(),
        'total_size_gb': Video.objects.filter(status='summary_completed').aggregate(
            total=models.Sum('file_size')
        )['total'] or 0,
        'this_week': Video.objects.filter(
            status='summary_completed',
            created_at__gte=timezone.now() - timedelta(days=7)
        ).count(),
        'engines_used': Summary.objects.values('engine').annotate(
            count=Count('id')
        ).order_by('-count'),
    }
    
    # GB 변환
    stats['total_size_gb'] = round(stats['total_size_gb'] / (1024**3), 2)
    
    return Response(stats)
```

### templates/web_viewer/video_list.html
```html
<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>강의 영상 라이브러리</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <script src="https://unpkg.com/htmx.org@1.9.10"></script>
</head>
<body>
    <nav class="navbar navbar-expand-lg navbar-dark bg-primary">
        <div class="container">
            <a class="navbar-brand" href="{% url 'video_list' %}">📚 강의 라이브러리</a>
            
            <div class="d-flex">
                <!-- 검색 폼 -->
                <form class="d-flex me-3" method="get">
                    <input class="form-control me-2" type="search" name="search" 
                           placeholder="제목, 강사명 검색..." value="{{ request.GET.search }}">
                    <button class="btn btn-outline-light" type="submit">검색</button>
                </form>
                
                <!-- 대시보드 버튼 -->
                <a href="{% url 'dashboard' %}" class="btn btn-outline-light">📊 대시보드</a>
            </div>
        </div>
    </nav>

    <div class="container my-4">
        <!-- 통계 카드 -->
        <div class="row mb-4">
            <div class="col-md-3">
                <div class="card bg-primary text-white">
                    <div class="card-body">
                        <h5 class="card-title">총 영상</h5>
                        <h3>{{ total_videos }}개</h3>
                    </div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card bg-success text-white">
                    <div class="card-body">
                        <h5 class="card-title">최근 추가</h5>
                        <h3>{{ page_obj|length }}개</h3>
                    </div>
                </div>
            </div>
        </div>

        <!-- 날짜 필터 -->
        <div class="mb-3">
            <label class="form-label">날짜별 필터:</label>
            <div class="btn-group flex-wrap" role="group">
                <a href="{% url 'video_list' %}" class="btn btn-outline-secondary {% if not request.GET.date %}active{% endif %}">전체</a>
                {% for date in recent_dates|slice:":10" %}
                    <a href="?date={{ date|date:'Y-m-d' }}" 
                       class="btn btn-outline-secondary {% if request.GET.date == date|date:'Y-m-d' %}active{% endif %}">
                        {{ date|date:'m/d' }}
                    </a>
                {% endfor %}
            </div>
        </div>

        <!-- 영상 그리드 -->
        <div class="row">
            {% for video in videos %}
                <div class="col-lg-4 col-md-6 mb-4">
                    <div class="card h-100">
                        <!-- 썸네일 -->
                        {% if video.thumbnail_url %}
                            <img src="{{ video.thumbnail_url }}" class="card-img-top" alt="{{ video.title }}" style="height: 200px; object-fit: cover;">
                        {% else %}
                            <div class="card-img-top bg-light d-flex align-items-center justify-content-center" style="height: 200px;">
                                <span class="text-muted">📹</span>
                            </div>
                        {% endif %}
                        
                        <div class="card-body d-flex flex-column">
                            <h5 class="card-title">{{ video.title|truncatechars:60 }}</h5>
                            
                            <!-- 메타 정보 -->
                            <div class="text-muted small mb-2">
                                <div>👤 {{ video.uploader }}</div>
                                <div>📅 {{ video.upload_date|date:'Y-m-d' }}</div>
                                {% if video.duration %}
                                    <div>⏱️ {{ video.duration|floatformat:0 }}초</div>
                                {% endif %}
                                <div>💾 {{ video.formatted_file_size }}</div>
                            </div>
                            
                            <!-- 요약 미리보기 -->
                            {% if video.summary %}
                                <div class="mb-3 flex-grow-1">
                                    <h6 class="text-primary">📋 요약</h6>
                                    <p class="small">{{ video.summary.summary_short|truncatechars:120 }}</p>
                                    
                                    <!-- 핵심 포인트 -->
                                    {% if video.summary.key_points %}
                                        <div class="mt-2">
                                            <small class="text-muted">🎯 핵심 포인트:</small>
                                            <ul class="small">
                                                {% for point in video.summary.key_points|slice:":3" %}
                                                    <li>{{ point }}</li>
                                                {% endfor %}
                                            </ul>
                                        </div>
                                    {% endif %}
                                </div>
                            {% endif %}
                            
                            <!-- 액션 버튼 -->
                            <div class="mt-auto">
                                <a href="{% url 'video_detail' video.video_id %}" class="btn btn-primary btn-sm">
                                    📖 상세보기
                                </a>
                                {% if video.file_exists %}
                                    <a href="{{ video.file_path }}" class="btn btn-success btn-sm" target="_blank">
                                        ▶️ 재생
                                    </a>
                                {% endif %}
                                
                                <!-- AI 엔진 배지 -->
                                {% if video.summary %}
                                    <span class="badge bg-secondary">{{ video.summary.get_engine_display }}</span>
                                {% endif %}
                            </div>
                        </div>
                    </div>
                </div>
            {% empty %}
                <div class="col-12">
                    <div class="text-center py-5">
                        <h4 class="text-muted">영상이 없습니다</h4>
                        <p>첫 번째 크롤링을 기다려주세요.</p>
                    </div>
                </div>
            {% endfor %}
        </div>

        <!-- 페이지네이션 -->
        {% if is_paginated %}
            <nav aria-label="영상 목록 페이지네이션">
                <ul class="pagination justify-content-center">
                    {% if page_obj.has_previous %}
                        <li class="page-item">
                            <a class="page-link" href="?page=1{% if request.GET.search %}&search={{ request.GET.search }}{% endif %}{% if request.GET.date %}&date={{ request.GET.date }}{% endif %}">첫 페이지</a>
                        </li>
                        <li class="page-item">
                            <a class="page-link" href="?page={{ page_obj.previous_page_number }}{% if request.GET.search %}&search={{ request.GET.search }}{% endif %}{% if request.GET.date %}&date={{ request.GET.date }}{% endif %}">이전</a>
                        </li>
                    {% endif %}
                    
                    <li class="page-item active">
                        <span class="page-link">
                            {{ page_obj.number }} / {{ page_obj.paginator.num_pages }}
                        </span>
                    </li>
                    
                    {% if page_obj.has_next %}
                        <li class="page-item">
                            <a class="page-link" href="?page={{ page_obj.next_page_number }}{% if request.GET.search %}&search={{ request.GET.search }}{% endif %}{% if request.GET.date %}&date={{ request.GET.date }}{% endif %}">다음</a>
                        </li>
                        <li class="page-item">
                            <a class="page-link" href="?page={{ page_obj.paginator.num_pages }}{% if request.GET.search %}&search={{ request.GET.search }}{% endif %}{% if request.GET.date %}&date={{ request.GET.date }}{% endif %}">마지막</a>
                        </li>
                    {% endif %}
                </ul>
            </nav>
        {% endif %}
    </div>

    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
</body>
</html>
```

---

## 🐳 Docker 및 배포 설정

### Dockerfile
```dockerfile
FROM python:3.11-slim

# 시스템 패키지 설치
RUN apt-get update && apt-get install -y \
    cron \
    ffmpeg \
    curl \
    && rm -rf /var/lib/apt/lists/*

# 작업 디렉토리 설정
WORKDIR /app

# Python 의존성 설치
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 소스 코드 복사
COPY . .

# 정적 파일 수집
RUN python manage.py collectstatic --noinput

# Celery 및 Django 실행 스크립트
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/entrypoint.sh"]
```

### docker-compose.yml
```yaml
version: '3.8'

services:
  # Redis (Celery 브로커)
  redis:
    image: redis:7-alpine
    restart: unless-stopped
    volumes:
      - redis_data:/data
    networks:
      - band-network

  # PostgreSQL
  postgres:
    image: postgres:15-alpine
    restart: unless-stopped
    environment:
      POSTGRES_DB: band_downloader
      POSTGRES_USER: band_user
      POSTGRES_PASSWORD: band_password
    volumes:
      - postgres_data:/var/lib/postgresql/data
    networks:
      - band-network

  # Django 웹 애플리케이션
  web:
    build: .
    restart: unless-stopped
    environment:
      - DJANGO_SETTINGS_MODULE=band_downloader.settings
      - CELERY_BROKER_URL=redis://redis:6379/0
      - DATABASE_URL=postgres://band_user:band_password@postgres:5432/band_downloader
    env_file:
      - .env
    volumes:
      - /volume4/media/lectures:/app/media/lectures  # 시놀로지 경로
      - /volume1/docker/band-downloader/logs:/app/logs
      - /volume1/docker/band-downloader/config:/app/config
    ports:
      - "8000:8000"
    depends_on:
      - redis
      - postgres
    networks:
      - band-network
    command: ["gunicorn", "--bind", "0.0.0.0:8000", "band_downloader.wsgi:application"]

  # Celery Worker
  celery_worker:
    build: .
    restart: unless-stopped
    environment:
      - DJANGO_SETTINGS_MODULE=band_downloader.settings
      - CELERY_BROKER_URL=redis://redis:6379/0
      - DATABASE_URL=postgres://band_user:band_password@postgres:5432/band_downloader
    env_file:
      - .env
    volumes:
      - /volume4/media/lectures:/app/media/lectures
      - /volume1/docker/band-downloader/logs:/app/logs
      - /volume1/docker/band-downloader/config:/app/config
    depends_on:
      - redis
      - postgres
    networks:
      - band-network
    command: ["celery", "-A", "band_downloader", "worker", "--loglevel=info"]

  # Celery Beat (스케줄러)
  celery_beat:
    build: .
    restart: unless-stopped
    environment:
      - DJANGO_SETTINGS_MODULE=band_downloader.settings
      - CELERY_BROKER_URL=redis://redis:6379/0
      - DATABASE_URL=postgres://band_user:band_password@postgres:5432/band_downloader
    env_file:
      - .env
    volumes:
      - /volume4/media/lectures:/app/media/lectures
      - /volume1/docker/band-downloader/logs:/app/logs
      - celery_beat_data:/app/celerybeat-schedule
    depends_on:
      - redis
      - postgres
    networks:
      - band-network
    command: ["celery", "-A", "band_downloader", "beat", "--loglevel=info"]

  # Nginx (선택적)
  nginx:
    image: nginx:alpine
    restart: unless-stopped
    volumes:
      - ./nginx.conf:/etc/nginx/nginx.conf
      - /volume4/media/lectures:/var/www/media/lectures:ro
    ports:
      - "80:80"
    depends_on:
      - web
    networks:
      - band-network

volumes:
  postgres_data:
  redis_data:
  celery_beat_data:

networks:
  band-network:
    driver: bridge
```

### requirements.txt
```txt
Django==4.2.7
djangorestframework==3.14.0
django-cors-headers==4.3.1
django-environ==0.11.2

# 데이터베이스
psycopg2-binary==2.9.9

# 비동기 처리
celery==5.3.4
redis==5.0.1

# 웹 크롤링
requests==2.31.0
beautifulsoup4==4.12.2
lxml==4.9.3

# 동영상 다운로드
yt-dlp==2023.12.30

# AI API
openai==1.3.7
anthropic==0.7.8

# 웹서버
gunicorn==21.2.0

# 유틸리티
python-dotenv==1.0.0
Pillow==10.1.0
```

---

## ⚙️ Django Settings 구성

### band_downloader/settings.py
```python
import os
from pathlib import Path
import environ

# 환경변수 로드
env = environ.Env(
    DEBUG=(bool, False)
)

BASE_DIR = Path(__file__).resolve().parent.parent

# 환경변수 파일 로드
environ.Env.read_env(BASE_DIR / '.env')

# 기본 설정
SECRET_KEY = env('SECRET_KEY')
DEBUG = env('DEBUG')
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['localhost', '127.0.0.1'])

# 애플리케이션
DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

THIRD_PARTY_APPS = [
    'rest_framework',
    'corsheaders',
]

LOCAL_APPS = [
    'apps.core',
    'apps.crawler',
    'apps.downloader', 
    'apps.summarizer',
    'apps.web_viewer',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'band_downloader.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

# 데이터베이스
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env('DB_NAME'),
        'USER': env('DB_USER'),
        'PASSWORD': env('DB_PASSWORD'),
        'HOST': env('DB_HOST', default='localhost'),
        'PORT': env('DB_PORT', default='5432'),
    }
}

# Celery 설정
CELERY_BROKER_URL = env('CELERY_BROKER_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND', default='redis://localhost:6379/0')
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TIMEZONE = 'Asia/Seoul'

# Celery Beat 스케줄
from celery.schedules import crontab
CELERY_BEAT_SCHEDULE = {
    'daily-crawl-and-download': {
        'task': 'apps.downloader.tasks.daily_crawl_and_download',
        'schedule': crontab(hour=3, minute=0),  # 매일 오전 3시
    },
}

# AI API 설정
SUMMARY_ENGINE = env('SUMMARY_ENGINE', default='openai')  # openai|claude|perplexity|ollama
OPENAI_API_KEY = env('OPENAI_API_KEY', default='')
CLAUDE_API_KEY = env('CLAUDE_API_KEY', default='')
PERPLEXITY_API_KEY = env('PERPLEXITY_API_KEY', default='')
OLLAMA_BASE_URL = env('OLLAMA_BASE_URL', default='http://localhost:11434')

# 밴드 설정
BAND_ID = env('BAND_ID')
BAND_LOGIN_EMAIL = env('BAND_LOGIN_EMAIL', default='')

# 미디어 파일
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# 정적 파일
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']

# REST Framework
REST_FRAMEWORK = {
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
}

# 로깅
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'file': {
            'level': 'INFO',
            'class': 'logging.handlers.TimedRotatingFileHandler',
            'filename': BASE_DIR / 'logs' / 'django.log',
            'when': 'midnight',
            'backupCount': 30,
            'formatter': 'verbose',
        },
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['file', 'console'],
        'level': 'INFO',
    },
}

# 국제화
LANGUAGE_CODE = 'ko-kr'
TIME_ZONE = 'Asia/Seoul'
USE_I18N = True
USE_TZ = True

# 보안
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
```

---

## 🎯 추가 권장 기능

### 1. 고급 검색 및 필터링
- **태그 시스템**: 강의 주제별 태그 자동 생성
- **난이도 분석**: AI가 판단한 강의 난이도 표시
- **시청 시간 예측**: 자막 분석을 통한 실제 시청 시간 계산
- **감정 분석**: 강의 톤 분석 (긍정/부정/중성)

### 2. 학습 관리 기능
```python
class WatchHistory(models.Model):
    """시청 이력 모델"""
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    video = models.ForeignKey(Video, on_delete=models.CASCADE)
    watched_duration = models.IntegerField(default=0)  # 시청한 시간(초)
    last_position = models.IntegerField(default=0)  # 마지막 시청 위치
    completed = models.BooleanField(default=False)
    
class Bookmark(models.Model):
    """북마크 모델"""
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    video = models.ForeignKey(Video, on_delete=models.CASCADE)
    position = models.IntegerField()  # 북마크 위치(초)
    note = models.TextField(blank=True)  # 개인 메모
```

### 3. Plex 연동 자동화
```python
# apps/integrations/plex_service.py
class PlexIntegrationService:
    """Plex 서버 연동 서비스"""
    
    def refresh_library(self):
        """Plex 라이브러리 새로고침"""
        plex_server = env('PLEX_SERVER_URL')
        plex_token = env('PLEX_TOKEN')
        
        # API 호출로 라이브러리 스캔 요청
        requests.get(f"{plex_server}/library/sections/1/refresh?X-Plex-Token={plex_token}")
    
    def create_collection(self, date_range):
        """날짜별 컬렉션 생성"""
        # 주간/월간 컬렉션 자동 생성
        pass
```

### 4. 모바일 앱 연동 API
```python
# apps/api/mobile_views.py
@api_view(['GET'])
def mobile_video_feed(request):
    """모바일용 영상 피드"""
    videos = Video.objects.filter(status='summary_completed').select_related('summary')[:50]
    
    # 모바일 최적화 데이터 구조
    data = []
    for video in videos:
        data.append({
            'id': video.video_id,
            'title': video.title,
            'summary': video.summary.summary_short if video.summary else '',
            'thumbnail': video.thumbnail_url,
            'duration': video.duration,
            'file_url': f"/media/{video.file_path}",
        })
    
    return Response(data)
```

### 5. 알림 시스템
```python
# apps/notifications/tasks.py
@shared_task
def send_daily_digest():
    """일일 다이제스트 이메일 발송"""
    today_videos = Video.objects.filter(
        status='summary_completed',
        created_at__date=timezone.now().date()
    )
    
    if today_videos.exists():
        # 이메일 템플릿으로 일일 요약 발송
        send_mail(
            subject=f"📚 오늘의 새로운 강의 {today_videos.count()}개",
            message="새로운 강의가 추가되었습니다.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=['admin@example.com'],
        )
```

### 6. 백업 및 동기화
```python
@shared_task
def backup_summaries():
    """요약 데이터 백업"""
    summaries = Summary.objects.all()
    backup_data = []
    
    for summary in summaries:
        backup_data.append({
            'video_id': summary.video.video_id,
            'summary_short': summary.summary_short,
            'summary_detailed': summary.summary_detailed,
            'key_points': summary.key_points,
            'created_at': summary.created_at.isoformat(),
        })
    
    # JSON 파일로 백업
    backup_file = f"/backups/summaries_{timezone.now().strftime('%Y%m%d')}.json"
    with open(backup_file, 'w', encoding='utf-8') as f:
        json.dump(backup_data, f, ensure_ascii=False, indent=2)
```

---

## 🚀 배포 및 실행 가이드

### 초기 설정
```bash
# 1. 프로젝트 클론
git clone <repository>
cd band_downloader_project

# 2. 환경변수 설정
cp .env.example .env
# .env 파일 편집

# 3. Docker Compose 실행
docker-compose up -d

# 4. 데이터베이스 마이그레이션
docker-compose exec web python manage.py migrate

# 5. 슈퍼유저 생성
docker-compose exec web python manage.py createsuperuser

# 6. 밴드 그룹 추가
docker-compose exec web python manage.py shell
>>> from apps.crawler.models import BandGroup
>>> BandGroup.objects.create(band_id='YOUR_BAND_ID', name='강의 밴드', is_active=True)

# 7. 첫 크롤링 실행 (테스트)
docker-compose exec web python manage.py shell
>>> from apps.downloader.tasks import daily_crawl_and_download
>>> daily_crawl_and_download.delay()
```

### 접속 URL
- **웹 뷰어**: http://localhost:8000/
- **Django Admin**: http://localhost:8000/admin/
- **API**: http://localhost:8000/api/videos/

이 Django 기반 시스템으로 **완전 자동화된 강의 영상 수집·요약·관리 플랫폼**을 구축할 수 있으며, Plex 연동과 웹 뷰어로 편리한 시청 환경까지 제공합니다. 🎯