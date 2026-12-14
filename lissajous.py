import numpy as np
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation
from matplotlib.widgets import Button
from matplotlib.patches import Rectangle
from matplotlib.transforms import Bbox, IdentityTransform
from math import gcd
from fractions import Fraction
import sounddevice as sd
import tkinter as tk
from tkinter import simpledialog

# Убираем нижнюю панель инструментов matplotlib (домой/назад/зум/сохранение).
# Должно быть задано до создания фигуры.
plt.rcParams['toolbar'] = 'none'


class FastSlider:
    """Слайдер с blit-перерисовкой.

    При движении ползунка перерисовывается только его горизонтальная
    полоска (вся ширина фигуры на высоте осей слайдера), а не весь холст.
    Интерфейс совместим с matplotlib.widgets.Slider в объёме,
    используемом программой.
    """

    def __init__(self, ax, label, valmin, valmax, valinit=0.0):
        self.ax = ax
        self.valmin = float(valmin)
        self.valmax = float(valmax)
        self.val = float(min(max(valinit, self.valmin), self.valmax))
        self.eventson = True
        self.active = True
        self._callbacks = []
        self._dragging = False
        self._ready = False

        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_axis_off()
        ax.patch.set_visible(False)

        self._track = ax.plot([0, 1], [0.5, 0.5], color='0.7', lw=2,
                              solid_capstyle='round')[0]
        self._fill = ax.plot([], [], color='steelblue', lw=2,
                             solid_capstyle='round')[0]
        self._handle = ax.plot([], [], marker='o', markersize=9,
                               color='steelblue', markeredgecolor='white',
                               markeredgewidth=1, linestyle='none',
                               clip_on=False)[0]
        self.label = ax.text(-0.02, 0.5, label, transform=ax.transAxes,
                             ha='right', va='center', clip_on=False)
        self.valtext = ax.text(1.02, 0.5, '', transform=ax.transAxes,
                               ha='left', va='center', clip_on=False)

        fig = ax.figure
        fig.canvas.mpl_connect('button_press_event', self._on_press)
        fig.canvas.mpl_connect('motion_notify_event', self._on_move)
        fig.canvas.mpl_connect('button_release_event', self._on_release)
        fig.canvas.mpl_connect('draw_event', self._on_draw)

        self._update_artists()

    # --- API, совместимый с matplotlib.widgets.Slider ---
    def on_changed(self, func):
        self._callbacks.append(func)
        return func

    def set_label(self, text):
        if self.label.get_text() != text:
            self.label.set_text(text)
            self._blit_redraw()

    def set_val(self, val):
        val = min(max(float(val), self.valmin), self.valmax)
        if val == self.val:
            return
        self.val = val
        self._update_artists()
        self._blit_redraw()
        if self.eventson:
            for func in self._callbacks:
                func(val)

    def _update_artists(self):
        frac = (self.val - self.valmin) / (self.valmax - self.valmin)
        frac = min(max(frac, 0.0), 1.0)
        self._fill.set_data([0.0, frac], [0.5, 0.5])
        self._handle.set_data([frac], [0.5])
        self.valtext.set_text(f'{self.val:.2f}')

    def _on_draw(self, event):
        self._ready = True

    def _value_from_x(self, x):
        xdata = self.ax.transData.inverted().transform((x, 0))[0]
        frac = min(max(xdata, 0.0), 1.0)
        return self.valmin + frac * (self.valmax - self.valmin)

    def _on_press(self, event):
        if not self.active or event.inaxes is not self.ax:
            return
        self._dragging = True
        self.set_val(self._value_from_x(event.x))

    def _on_move(self, event):
        if self._dragging and self.active:
            self.set_val(self._value_from_x(event.x))

    def _on_release(self, event):
        self._dragging = False

    def _blit_redraw(self):
        if not self._ready:
            return
        fig = self.ax.figure
        canvas = fig.canvas
        renderer = canvas.get_renderer()
        bbox = self.ax.bbox
        x0, y0, x1, y1 = 0, bbox.y0, fig.bbox.x1, bbox.y1
        region = Bbox.from_extents(x0, y0, x1, y1)

        # Полоска у слайдеров всегда лежит на однотонном фоне фигуры,
        # поэтому её можно просто залить цветом фона.
        erase = Rectangle((x0, y0), x1 - x0, y1 - y0,
                          transform=IdentityTransform(),
                          facecolor=fig.get_facecolor(),
                          edgecolor='none', antialiased=False)
        erase.draw(renderer)
        for artist in (self._track, self._fill, self._handle,
                       self.label, self.valtext):
            self.ax.draw_artist(artist)
        canvas.blit(region)

# Параметры по умолчанию
params = {
    'A': 0.5,    # Амплитуда по X (громкость)
    'B': 0.5,    # Амплитуда по Y (громкость)
    'a': 220.0,  # Частота по X (Гц)
    'b': 440.0,  # Частота по Y (Гц)
    'delta': 0.0 # Фазовое смещение
}

# Настройки аудио
SAMPLE_RATE = 44100
audio_active = False
stream = None
mode_lissajous = True  # True = Лиссажу, False = x(t)/y(t)

# Создание фигуры
fig = plt.figure(figsize=(12, 9))
fig.canvas.manager.set_window_title('Lambda F генератор сигнала для фигур Лиссажу')

# Основной график Лиссажу
ax_lissajous = plt.axes([0.1, 0.45, 0.8, 0.45])
line_lissajous, = ax_lissajous.plot([], [], 'b-', lw=2, alpha=0.7)
point_lissajous, = ax_lissajous.plot([], [], 'ro', markersize=8)
time_text = ax_lissajous.text(0.02, 0.95, '', transform=ax_lissajous.transAxes)
ax_lissajous.set_title('Lambda F Лиссажу', pad=20)
ax_lissajous.set_xlabel('x(t) = A·sin(a·t + δ)')
ax_lissajous.set_ylabel('y(t) = B·sin(b·t)')
ax_lissajous.set_xlim(-1.5, 1.5)
ax_lissajous.set_ylim(-1.5, 1.5)
ax_lissajous.grid(True)

# График x(t)
ax_xt = plt.axes([0.1, 0.65, 0.8, 0.25])
line_xt, = ax_xt.plot([], [], 'g-', lw=2)
point_xt, = ax_xt.plot([], [], 'ro', markersize=6)
ax_xt.set_title('Lambda F Лиссажу', pad=20)
ax_xt.set_ylabel('x(t)')
ax_xt.grid(True)
ax_xt.set_xlim(0, 2*np.pi)
ax_xt.set_ylim(-1.2, 1.2)
ax_xt.set_visible(False)

# График y(t)
ax_yt = plt.axes([0.1, 0.35, 0.8, 0.25])
line_yt, = ax_yt.plot([], [], 'r-', lw=2)
point_yt, = ax_yt.plot([], [], 'ro', markersize=6)
ax_yt.set_xlabel('t')
ax_yt.set_ylabel('y(t)')
ax_yt.grid(True)
ax_yt.set_xlim(0, 2*np.pi)
ax_yt.set_ylim(-1.2, 1.2)
ax_yt.set_visible(False)

# Слайдеры
slider_axes = {
    'A': plt.axes([0.15, 0.25, 0.65, 0.03]),
    'B': plt.axes([0.15, 0.20, 0.65, 0.03]),
    'a': plt.axes([0.15, 0.15, 0.65, 0.03]),
    'b': plt.axes([0.15, 0.10, 0.65, 0.03]),
    'delta': plt.axes([0.15, 0.05, 0.65, 0.03])
}

sliders = {
    'A': FastSlider(slider_axes['A'], 'Громкость X', 0.0, 1.0, valinit=params['A']),
    'B': FastSlider(slider_axes['B'], 'Громкость Y', 0.0, 1.0, valinit=params['B']),
    'a': FastSlider(slider_axes['a'], 'Частота X (Гц)', 100, 1000, valinit=params['a']),
    'b': FastSlider(slider_axes['b'], 'Частота Y (Гц)', 100, 1000, valinit=params['b']),
    'delta': FastSlider(slider_axes['delta'], 'Смещение δ', 0, 2*np.pi, valinit=params['delta'])
}

def update_params(val):
    for name in params:
        params[name] = sliders[name].val

for slider in sliders.values():
    slider.on_changed(update_params)

# Кнопка переключения звуковых каналов
swap_ax = plt.axes([0.8, 0.01, 0.15, 0.04])
swap_button = Button(swap_ax, 'Сменить аудио каналы', color='lightcyan')

audio_channels_swapped = False

def swap_audio_channels(event):
    global audio_channels_swapped
    
    # Меняем состояние флага
    audio_channels_swapped = not audio_channels_swapped
    
    # Обновляем текст кнопки
    if audio_channels_swapped:
        swap_button.label.set_text('Каналы: R-L')
    else:
        swap_button.label.set_text('Каналы: L-R')
    
    fig.canvas.draw_idle()
# Кнопка звука
audio_ax = plt.axes([0.05, 0.01, 0.1, 0.04])
audio_button = Button(audio_ax, 'Звук ВКЛ', color='lightgoldenrodyellow')

def toggle_audio(event):
    global audio_active
    if audio_active:
        audio_active = False
        audio_button.label.set_text('Звук ВКЛ')
        stop_audio_stream()
    else:
        audio_active = True
        audio_button.label.set_text('Звук ВЫКЛ')
        start_audio_stream()

audio_button.on_clicked(toggle_audio)

t_audio_global = 0.0
def audio_callback(outdata, frames, time_info, status):
    global t_audio_global
    t = (np.arange(frames) + t_audio_global) / SAMPLE_RATE
    t_audio_global += frames

    left = params['A'] * np.sin(2 * np.pi * params['a'] * t + params['delta'])
    right = params['B'] * np.sin(2 * np.pi * params['b'] * t)
    
    # Меняем каналы местами если флаг установлен
    if audio_channels_swapped:
        stereo_sound = np.column_stack((right, left)).astype(np.float32)
    else:
        stereo_sound = np.column_stack((left, right)).astype(np.float32)
    
    outdata[:] = stereo_sound

swap_button.on_clicked(swap_audio_channels)
def start_audio_stream():
    global stream, t_audio_global
    t_audio_global = 0.0
    stream = sd.OutputStream(
        samplerate=SAMPLE_RATE,
        channels=2,
        callback=audio_callback
    )
    stream.start()

def stop_audio_stream():
    global stream
    if stream is not None:
        stream.stop()
        stream.close()
        stream = None

# Кнопка переключения режима
mode_ax = plt.axes([0.2, 0.01, 0.15, 0.04])
mode_button = Button(mode_ax, 'Режим: Лиссажу', color='lightblue')

def toggle_mode(event):
    global mode_lissajous
    mode_lissajous = not mode_lissajous

    if mode_lissajous:
        mode_button.label.set_text('Режим: Лиссажу')
        ax_lissajous.set_visible(True)
        ax_xt.set_visible(False)
        ax_yt.set_visible(False)
    else:
        mode_button.label.set_text('Режим: x(t), y(t)')
        ax_lissajous.set_visible(False)
        ax_xt.set_visible(True)
        ax_yt.set_visible(True)

    # Перерисовываем синхронно: области Лиссажу (0.45..0.90) и x(t)/y(t)
    # пересекаются, поэтому анимации нужно заново снять фоновые копии
    # новых осей, иначе старый blit-кэш рисует графики поверх чужих осей.
    fig.canvas.draw()
    cache = getattr(ani, '_blit_cache', None)
    if cache is not None:
        cache.clear()

mode_button.on_clicked(toggle_mode)

# Кнопка полноэкранного режима
fullscreen_ax = plt.axes([0.4, 0.01, 0.15, 0.04])
fullscreen_button = Button(fullscreen_ax, 'На весь экран', color='lightgray')

def toggle_fullscreen(event):
    fig.canvas.manager.full_screen_toggle()

fullscreen_button.on_clicked(toggle_fullscreen)

# Кнопка блокировки
lock_ax = plt.axes([0.6, 0.01, 0.15, 0.04])
lock_button = Button(lock_ax, 'Заблокировать', color='salmon')

interface_locked = False
PASSWORD = "1234"

def set_sliders_active(state):
    for slider in sliders.values():
        slider.eventson = state
        slider.active = state

def set_buttons_active(state):
    audio_button.eventson = state
    mode_button.eventson = state
    fullscreen_button.eventson = state

def lock_interface(event):
    global interface_locked

    if not interface_locked:
        # Блокируем интерфейс
        set_sliders_active(False)
        set_buttons_active(False)
        interface_locked = True
        lock_button.label.set_text("Разблокировать")
        lock_button.color = 'lightgreen'
    else:
        root = tk.Tk()
        root.withdraw()
        password = simpledialog.askstring("Разблокировка", "Введите пароль:", show='*')
        root.destroy()

        if password == PASSWORD:
            set_sliders_active(True)
            set_buttons_active(True)
            interface_locked = False
            lock_button.label.set_text("Заблокировать")
            lock_button.color = 'salmon'
        else:
            print("Неверный пароль!")

lock_button.on_clicked(lock_interface)

# Текущий активный слайдер
current_active_slider = None
def get_active_slider(event):
    global current_active_slider
    for name, slider in sliders.items():
        if slider.ax == event.inaxes:
            current_active_slider = slider
            return slider
    return None

# Обработчик событий колеса мыши
def on_scroll(event):
    if interface_locked:
        return
    
    slider = get_active_slider(event)
    if slider is None:
        return
    
    # Определяем шаг изменения в зависимости от слайдера
    if slider == sliders['a'] or slider == sliders['b']:
        step = 1  # Шаг 1 для частот
        current_val = round(slider.val)  # Округляем текущее значение
    else:
        step = (slider.valmax - slider.valmin) / 100  # 1% от диапазона для остальных
        current_val = slider.val
    
    if event.button == 'up':
        new_val = min(current_val + step, slider.valmax)
    else:
        new_val = max(current_val - step, slider.valmin)
    if slider == sliders['a'] or slider == sliders['b']:
        new_val = round(new_val)
    
    slider.set_val(new_val)
    update_params(new_val)

# Обработчик событий клавиатуры (стрелки)
def on_key(event):
    if interface_locked:
        return
    
    slider = current_active_slider
    if slider is None:
        return

    if slider == sliders['a'] or slider == sliders['b']:
        step = 1 
        current_val = round(slider.val) 
    else:
        step = (slider.valmax - slider.valmin) / 100  
        current_val = slider.val
    
    if event.key == 'up' or event.key == 'right':
        new_val = min(current_val + step, slider.valmax)
    elif event.key == 'down' or event.key == 'left':
        new_val = max(current_val - step, slider.valmin)
    else:
        return
    
    if slider == sliders['a'] or slider == sliders['b']:
        new_val = round(new_val)
    
    slider.set_val(new_val)
    update_params(new_val)


# Глобальные переменные для ввода с клавиатуры
current_input = ""
current_active_slider = None
last_active_slider = None

def on_motion(event):
    global current_input, current_active_slider, last_active_slider
    
    if event.inaxes:
        # Проверяем, находится ли курсор над слайдером
        for name, slider in sliders.items():
            if slider.ax == event.inaxes:
                # Если перешли на новый слайдер - сбрасываем ввод
                if slider != last_active_slider:
                    current_input = ""
                    last_active_slider = slider
                current_active_slider = slider
                return
        
    # Если курсор не над слайдером - сбрасываем активный слайдер
    if current_active_slider is not None:
        current_active_slider = None
        current_input = ""
        update_slider_labels()

def on_key_press(event):
    global current_input
    
    # Клавиши закрытия окна ('q', 'ctrl+w', ...): сначала гасим таймер
    # анимации, иначе он может сработать уже после уничтожения фигуры.
    if event.key in plt.rcParams['keymap.quit']:
        stop_animation()
        return
    
    if interface_locked or current_active_slider is None:
        return
    
    # Цифры добавляем к текущему вводу
    if event.key in '0123456789':
        current_input += event.key
        update_slider_from_input()
    
    # Точка/запятая для десятичных дробей
    elif event.key in ['.', ','] and '.' not in current_input:
        current_input += '.'
        update_slider_from_input()
    
    # Backspace - удаляем последний символ
    elif event.key == 'backspace' and len(current_input) > 0:
        current_input = current_input[:-1]
        update_slider_from_input()
    
    # Escape или Enter - сбрасываем ввод
    elif event.key in ['escape', 'enter']:
        current_input = ""
    
    # Стрелки - стандартная обработка
    elif event.key in ['up', 'down', 'left', 'right']:
        on_key(event)  # Вызываем существующий обработчик стрелок
        return              # слайдер сам перерисует своё значение
    else:
        return
    
    # Менялась только подпись — перерисовка будет отложенной (draw_idle)
    update_slider_labels()

def update_slider_from_input():
    global current_input
    
    if current_active_slider is None or not current_input:
        return
    
    try:
        new_value = float(current_input)
        
        # Для частот округляем до целого
        if current_active_slider in [sliders['a'], sliders['b']]:
            new_value = round(new_value)
        
        # Проверяем границы
        new_value = max(current_active_slider.valmin, 
                       min(current_active_slider.valmax, new_value))
        
        current_active_slider.set_val(new_value)
        update_params(new_value)
        
    except ValueError:
        pass  # Игнорируем некорректный ввод

# Описания параметров для отображения
params_descriptions = {
    'A': 'Громкость X',
    'B': 'Громкость Y',
    'a': 'Частота X (Гц)',
    'b': 'Частота Y (Гц)',
    'delta': 'Смещение δ'
}

def update_slider_labels():
    for name, slider in sliders.items():
        if slider is current_active_slider and current_input:
            # Временное отображение вводимого значения
            slider.set_label(f"{params_descriptions[name]}: {current_input}")
        else:
            # Только название: значение слайдер показывает сам (valtext)
            slider.set_label(params_descriptions[name])

# Подключаем обработчики
fig.canvas.mpl_connect('key_press_event', on_key_press)
fig.canvas.mpl_connect('motion_notify_event', on_motion)
fig.canvas.mpl_connect('scroll_event', on_scroll)

# Анимация
FRAMES = 200                            # кадров в цикле (при interval=20 мс — 4 с)
_last_time_text = None
_curve_cache = {'key': None}

def ratio_terms(a, b, max_terms=24):
    """Приведённые целые числа циклов X и Y за один замкнутый период.

    Слишком «дробные» соотношения (например, 999:1000) заменяются
    ближайшим простым (1:1): иначе для замыкания пришлось бы рисовать
    тысячи периодов — фигура становилась бы кашей и тормозила анимацию.
    """
    ia = max(1, int(round(a)))
    ib = max(1, int(round(b)))
    g = gcd(ia, ib)
    nx, ny = ia // g, ib // g
    if max(nx, ny) > max_terms:
        fr = Fraction(nx, ny).limit_denominator(max_terms)
        nx, ny = fr.numerator, fr.denominator
    return nx, ny

def curve_arrays(nx, ny):
    """Сетка t и sin/cos для пары частот; пересчёт только при смене частот."""
    n = int(min(20000, max(1000, 50 * max(nx, ny))))
    key = (nx, ny, n)
    c = _curve_cache
    if c.get('key') != key:
        t = np.linspace(0.0, 2*np.pi, n)
        c.clear()
        c.update(key=key, t=t,
                 sx=np.sin(nx * t), cx=np.cos(nx * t),
                 sy=np.sin(ny * t))
    return c

def init():
    line_lissajous.set_data([], [])
    point_lissajous.set_data([], [])
    time_text.set_text('')

    line_xt.set_data([], [])
    point_xt.set_data([], [])
    line_yt.set_data([], [])
    point_yt.set_data([], [])

    return line_lissajous, point_lissajous, time_text, line_xt, point_xt, line_yt, point_yt

def animate(i):
    global _last_time_text
    # Рисуем приведённое соотношение частот: за один цикл t = 0..2π
    # фигура проходит nx и ny полных периодов и замыкается точно.
    nx, ny = ratio_terms(params['a'], params['b'])
    c = curve_arrays(nx, ny)
    A, B, delta = params['A'], params['B'], params['delta']

    x = A * (c['sx'] * np.cos(delta) + c['cx'] * np.sin(delta))
    y = B * c['sy']
    current_t = 2*np.pi * i / FRAMES
    x_point = A * np.sin(nx * current_t + delta)
    y_point = B * np.sin(ny * current_t)

    if mode_lissajous:
        line_lissajous.set_data(x, y)
        point_lissajous.set_data([x_point], [y_point])
        text = (f'Частоты: {params["a"]:.1f} Гц (X) и {params["b"]:.1f} Гц (Y)\n'
                f'Громкость: X={params["A"]:.1f}, Y={params["B"]:.1f}\n'
                f'Рисунок: {nx}:{ny}')
        if text != _last_time_text:
            time_text.set_text(text)
            _last_time_text = text
        return line_lissajous, point_lissajous, time_text
    else:
        line_xt.set_data(c['t'], x)
        point_xt.set_data([current_t], [x_point])
        line_yt.set_data(c['t'], y)
        point_yt.set_data([current_t], [y_point])
        return line_xt, point_xt, line_yt, point_yt

ani = FuncAnimation(fig, animate, frames=FRAMES, init_func=init,
                    interval=20, blit=True)

def stop_animation():
    try:
        ani._stop()
    except Exception:
        pass

def on_close(event):
    global audio_active
    audio_active = False
    stop_animation()
    stop_audio_stream()

def close_app(event=None):
    # Своё закрытие окна: сначала останавливаем анимацию, потом закрываем
    # фигуру. В новых matplotlib при уничтожении менеджера фигура теряет
    # GUI-canvas, и таймер blit-анимации может упасть с AttributeError.
    global audio_active
    stop_animation()
    audio_active = False
    stop_audio_stream()
    plt.close(fig)

_protocol_installed = False
def _install_close_protocol(event=None):
    global _protocol_installed
    if _protocol_installed:
        return
    manager = fig.canvas.manager
    window = getattr(manager, 'window', None)
    if window is not None:
        window.protocol('WM_DELETE_WINDOW', close_app)
        _protocol_installed = True

fig.canvas.mpl_connect('close_event', on_close)
fig.canvas.mpl_connect('draw_event', _install_close_protocol)
plt.show()