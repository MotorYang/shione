import asyncio
import json
import sys
import os
import threading
import time
import io
import re
import uuid
import difflib
import numpy as np
import sounddevice as sd
import torch
from funasr import AutoModel
import google.generativeai as genai
import pygame
import websockets
from protocols import MsgType, full_client_request, receive_message

# --- 1. 常量与配置 ---
# 导入敏感配置（核心修改）
try:
    from config import (
        VOLC_APPID, VOLC_ACCESS_TOKEN, VOLC_RESOURCE_ID, VOLC_VOICE_TYPE,
        GEMINI_API_KEY, GEMINI_PROXY
    )
except ImportError:
    # 备用方案：如果没找到config.py，从环境变量读取
    VOLC_APPID = os.getenv("VOLC_APPID", "")
    VOLC_ACCESS_TOKEN = os.getenv("VOLC_ACCESS_TOKEN", "")
    VOLC_RESOURCE_ID = os.getenv("VOLC_RESOURCE_ID", "")
    VOLC_VOICE_TYPE = os.getenv("VOLC_VOICE_TYPE", "")
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    GEMINI_PROXY = os.getenv("GEMINI_PROXY", "")

ASSISTANT_NAME = "Shione"

# 音频参数
SAMPLE_RATE = 16000
VAD_THRESHOLD = 0.005
SILENCE_DURATION = 0.8
COOL_DOWN_TIME = 0.8

# --- 核心功能配置 ---
# 1. 休眠/唤醒关键词配置
WAKE_UP_KEYWORDS = ["醒醒", "小夏", "Shione", "你在吗", "出来"]  # 唤醒关键词
SLEEP_KEYWORDS = ["休眠", "睡觉", "闭嘴", "退下", "安静"]       # 休眠关键词
SIMILARITY_THRESHOLD = 0.6  # 关键词相似度阈值

# 2. 情感匹配配置（文本关键词 -> 情感类型 + 强度 + 语速）
EMOTION_RULES = {
    "happy": {
        "keywords": ["开心", "高兴", "快乐", "真棒", "太好了", "厉害", "喜欢"],
        "emotion": "happy",
        "emotion_scale": 1.3,
        "speed_ratio": 1.3
    },
    "sad": {
        "keywords": ["难过", "伤心", "哭", "遗憾", "可惜", "失望"],
        "emotion": "sad",
        "emotion_scale": 1.2,
        "speed_ratio": 0.8
    },
    "angry": {
        "keywords": ["生气", "讨厌", "烦", "气死", "可恶", "不开心"],
        "emotion": "angry",
        "emotion_scale": 1.2,
        "speed_ratio": 1.1
    },
    "neutral": {  # 默认中性
        "keywords": [],
        "emotion": "neutral",
        "emotion_scale": 1.0,
        "speed_ratio": 1.2
    }
}

def debug_log(category, message):
    t = time.time()
    print(f"[{time.strftime('%H:%M:%S', time.localtime(t))}.{int((t % 1) * 1000):03d}][{category}] {message}", flush=True)

# --- 工具函数 ---
def get_text_similarity(text1, text2):
    """计算文本相似度（处理语音识别误差）"""
    return difflib.SequenceMatcher(None, text1, text2).ratio()

def match_keyword(text, keyword_list):
    """检测文本是否包含目标关键词（支持相似度匹配）"""
    text_lower = text.lower().strip()
    for keyword in keyword_list:
        if get_text_similarity(text_lower, keyword.lower()) > SIMILARITY_THRESHOLD:
            return True
        if keyword.lower() in text_lower:
            return True
    return False

def analyze_text_emotion(text):
    """分析文本情感，返回对应的情感配置"""
    text_lower = text.lower()
    # 遍历情感规则，匹配关键词
    for emotion_type, rule in EMOTION_RULES.items():
        if emotion_type == "neutral":
            continue  # 最后用默认
        for keyword in rule["keywords"]:
            if keyword in text_lower:
                debug_log("EMOTION", f"匹配到{emotion_type}情感，关键词：{keyword}")
                return rule
    # 无匹配则返回中性
    return EMOTION_RULES["neutral"]

def clean_tts_text(text):
    """清洗TTS文本，移除颜文字、特殊符号"""
    if not text:
        return ""
    # 第一步：移除颜文字和特殊符号（括号、表情符号等）
    text = re.sub(r'[()（）【】\^▽≦≥∇＾～\s]+', ' ', text)
    # 第二步：只保留中文、英文、数字、常用标点
    text = re.sub(r'[^\u4e00-\u9fa5a-zA-Z0-9，。！？；：""'']', '', text)
    # 第三步：去除多余空格
    return re.sub(r'\s+', ' ', text).strip()

# --- 3. TTS 模块（整合文本清洗+自动情感）---
class TTSModule:
    def __init__(self):
        try:
            pygame.mixer.init(frequency=24000, buffer=4096)
        except:
            debug_log("ERROR", "音频设备初始化失败")
        self.text_queue = asyncio.Queue()
        self.audio_queue = asyncio.Queue()
        self.is_playing = False

    def start(self):
        asyncio.create_task(self._synthesis_worker())
        asyncio.create_task(self._playback_worker())

    async def speak(self, text):
        if not text:
            return
        # 提前清洗文本，避免无效内容入队
        clean_content = clean_tts_text(text)
        if not clean_content:
            debug_log("FILTER", f"文本清洗后为空，原文本：{text}")
            return
        self.is_playing = True
        await self.text_queue.put(clean_content)

    async def _synthesis_worker(self):
        while True:
            text = await self.text_queue.get()
            try:
                # 再次清洗（双重保险）
                clean_content = clean_tts_text(text)
                if not clean_content:
                    debug_log("FILTER", "合成前文本清洗后为空，跳过")
                    continue
                # 根据文本自动分析情感配置
                emotion_config = analyze_text_emotion(clean_content)
                mp3_data = await self._fetch_volc_v3_audio(clean_content, emotion_config)
                if mp3_data:
                    await self.audio_queue.put(mp3_data)
            except Exception as e:
                debug_log("ERROR", f"TTS 合成失败: {e}")
            finally:
                self.text_queue.task_done()

    async def _fetch_volc_v3_audio(self, text, emotion_config):
        endpoint = "wss://openspeech.bytedance.com/api/v1/tts/ws_binary"
        headers = {"Authorization": f"Bearer;{VOLC_ACCESS_TOKEN.strip()}"}
        
        cluster = "volcano_icl" if VOLC_VOICE_TYPE.startswith("S_") else "volcano_tts"
        combined_audio = bytearray()
        
        try:
            async with websockets.connect(endpoint, additional_headers=headers) as ws:
                request_payload = {
                    "app": {
                        "appid": VOLC_APPID.strip(), 
                        "token": VOLC_ACCESS_TOKEN.strip(), 
                        "cluster": cluster, 
                        "resource_id": VOLC_RESOURCE_ID.strip()
                    },
                    "user": {"uid": str(uuid.uuid4())},
                    "audio": {
                        "voice_type": VOLC_VOICE_TYPE,
                        "encoding": "mp3",
                        "enable_emotion": True,
                        # 动态配置情感参数
                        "emotion": emotion_config["emotion"],
                        "emotion_scale": emotion_config["emotion_scale"],
                        "speed_ratio": emotion_config["speed_ratio"]
                    },
                    "request": {"reqid": str(uuid.uuid4()), "text": text, "operation": "submit"}
                }
                await full_client_request(ws, json.dumps(request_payload).encode())
                
                while True:
                    try:
                        msg = await receive_message(ws)
                    except websockets.exceptions.ConnectionClosedOK:
                        break
                    
                    if msg.type == MsgType.AudioOnlyServer:
                        combined_audio.extend(msg.payload)
                        if msg.sequence < 0:
                            break
                    elif msg.type == MsgType.Error:
                        debug_log("ERROR", f"TTS 错误: {msg.payload}")
                        break
                
                return bytes(combined_audio) if combined_audio else None
        except Exception as e:
            debug_log("ERROR", f"豆包连接失败: {e}")
            return None

    async def _playback_worker(self):
        while True:
            mp3_data = await self.audio_queue.get()
            try:
                self.is_playing = True
                pygame.mixer.music.load(io.BytesIO(mp3_data))
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    await asyncio.sleep(0.05)
            finally:
                self.audio_queue.task_done()
                if self.text_queue.empty() and self.audio_queue.empty():
                    await asyncio.sleep(COOL_DOWN_TIME)
                    self.is_playing = False

# --- 4. ASR 模块 ---
class ASRModule:
    def __init__(self):
        self.model = None

    def load_model(self):
        debug_log("INIT", "正在加载 SenseVoiceSmall...")
        self.model = AutoModel(model="iic/SenseVoiceSmall", trust_remote_code=True,
                               device="cuda" if torch.cuda.is_available() else "cpu",
                               disable_update=True, log_level="ERROR")

    def process_audio(self, audio_data):
        if not self.model:
            return None
        try:
            res = self.model.generate(input=audio_data, cache={}, language="zh", use_itn=True, batch_size_s=0, disable_pbar=True)
            if res:
                return re.sub(r'<\|.*?\|>', '', res[0]['text']).strip()
        except Exception as e:
            debug_log("ERROR", f"ASR 推理失败: {e}")
        return None

# --- 5. LLM 模块（禁止颜文字输出）---
class LLMModule:
    def __init__(self):
        os.environ['http_proxy'] = GEMINI_PROXY
        os.environ['https_proxy'] = GEMINI_PROXY
        genai.configure(api_key=GEMINI_API_KEY.strip())
        # 优化prompt：明确禁止颜文字和特殊符号
        persona = (
            f"你叫{ASSISTANT_NAME}，是一个女孩。性格甜美，会根据对话内容表现对应情绪。\n"
            "【规则】\n"
            "1. 当用户说唤醒关键词时，热情回应；说休眠关键词时，礼貌回应后停止对话。\n"
            "2. 输出内容口语化，简短自然，禁止Markdown格式、禁止颜文字、禁止特殊符号。\n"
            "3. 回复长度控制在50字以内，只使用中文常用标点（，。！？）。"
        )
        self.model = genai.GenerativeModel(model_name='gemini-2.0-flash', system_instruction=persona)
        self.chat_session = self.model.start_chat(history=[])

    async def chat_stream(self, text, on_sentence_callback):
        try:
            response = await self.chat_session.send_message_async(text, stream=True)
            buffer = ""
            async for chunk in response:
                if chunk.text:
                    buffer += chunk.text
                    sentences = re.split(r'([，。！？,!.?~\n]+)', buffer)
                    if len(sentences) > 1:
                        for i in range(0, len(sentences) - 1, 2):
                            s = sentences[i] + sentences[i + 1]
                            if len(s.strip()) > 1:
                                await on_sentence_callback(s.strip())
                        buffer = sentences[-1]
            if buffer.strip():
                await on_sentence_callback(buffer.strip())
        except Exception as e:
            debug_log("ERROR", f"LLM 报错: {e}")

# --- 6. VAD 录音引擎 ---
class VADRecorder:
    def __init__(self, callback, tts_module):
        self.callback = callback
        self.tts = tts_module
        self.running = False

    def start(self):
        self.running = True
        threading.Thread(target=self._record_loop, daemon=True).start()

    def _record_loop(self):
        debug_log("INIT", "VAD 监听已就绪")
        buffer = []
        is_speech = False
        silence_start = None

        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype='float32', blocksize=1024) as stream:
            while self.running:
                if self.tts.is_playing:
                    is_speech = False
                    buffer = []
                    time.sleep(0.1)
                    continue

                data, overflowed = stream.read(1024)
                if overflowed:
                    continue 

                energy = np.sqrt(np.mean(data ** 2))

                if energy > VAD_THRESHOLD:
                    if not is_speech:
                        debug_log("VAD", "检测到声音...")
                        is_speech = True
                        buffer = []
                    silence_start = None
                    buffer.append(data.flatten())
                else:
                    if is_speech:
                        buffer.append(data.flatten())
                        if silence_start is None:
                            silence_start = time.time()
                        elif time.time() - silence_start > SILENCE_DURATION:
                            is_speech = False
                            full_audio = np.concatenate(buffer)
                            if len(full_audio) > SAMPLE_RATE * 0.4 and not self.tts.is_playing:
                                self.callback(full_audio)
                            buffer = []

# --- 7. 总控引擎（休眠/唤醒+自动情感）---
class Engine:
    def __init__(self):
        self.asr = ASRModule()
        self.llm = LLMModule()
        self.tts = TTSModule()
        self.vad = VADRecorder(self.on_user_speech, self.tts)
        self.loop = None
        self.last_ai_text = ""
        self.is_sleep = False  # 默认唤醒状态

    def on_user_speech(self, audio_data):
        if self.loop:
            asyncio.run_coroutine_threadsafe(self.process_pipeline(audio_data), self.loop)

    async def process_pipeline(self, audio_data):
        # 1. ASR 识别
        text = await asyncio.to_thread(self.asr.process_audio, audio_data)
        if not text or len(text) < 1:
            debug_log("FILTER", "识别结果为空，忽略")
            return

        # 2. 回声过滤
        similarity = difflib.SequenceMatcher(None, text, self.last_ai_text).ratio()
        if similarity > 0.7:
            debug_log("FILTER", f"检测到回声，已忽略: {text}")
            return

        print(f"\n[你]: {text}")

        # --- 休眠/唤醒处理 ---
        # 检测唤醒关键词
        if self.is_sleep and match_keyword(text, WAKE_UP_KEYWORDS):
            self.is_sleep = False
            wake_up_reply = f"我醒啦～{ASSISTANT_NAME}随时为你服务"
            print(f"[{ASSISTANT_NAME}]: {wake_up_reply}")
            await self.tts.speak(wake_up_reply)
            self.last_ai_text = wake_up_reply
            return
        
        # 检测休眠关键词
        if not self.is_sleep and match_keyword(text, SLEEP_KEYWORDS):
            self.is_sleep = True
            sleep_reply = "好的～我先休眠啦，喊我名字就能唤醒我哦"
            print(f"[{ASSISTANT_NAME}]: {sleep_reply}")
            await self.tts.speak(sleep_reply)
            self.last_ai_text = sleep_reply
            return
        
        # 休眠状态下，忽略所有非唤醒关键词
        if self.is_sleep:
            debug_log("SLEEP", f"休眠状态，忽略非唤醒指令: {text}")
            return

        # --- 正常对话流程 ---
        print(f"[{ASSISTANT_NAME}]: ", end="", flush=True)
        current_ai_full_text = ""

        async def tts_callback(sentence):
            nonlocal current_ai_full_text
            current_ai_full_text += sentence
            print(sentence, end="", flush=True)
            await self.tts.speak(sentence)

        await self.llm.chat_stream(text, tts_callback)
        self.last_ai_text = current_ai_full_text
        print("\n")

    async def run(self):
        self.loop = asyncio.get_running_loop()
        await asyncio.to_thread(self.asr.load_model)
        self.tts.start()
        self.vad.start()
        debug_log("READY", f"{ASSISTANT_NAME}已就绪！\n- 唤醒关键词：{WAKE_UP_KEYWORDS}\n- 休眠关键词：{SLEEP_KEYWORDS}")
        while True:
            await asyncio.sleep(1)

if __name__ == "__main__":
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    os.environ['no_proxy'] = 'bytedance.com,volcengine.com,volces.com'

    engine = Engine()
    try:
        asyncio.run(engine.run())
    except KeyboardInterrupt:
        debug_log("EXIT", "程序已退出")