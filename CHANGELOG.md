# Registro de cambios

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/);
versiones según [PEP 440](https://peps.python.org/pep-0440/).

## Sin publicar

### Nuevo
- **Detener con fundido** (Shift+V o Ctrl+Shift+V, como en Winamp; también
  en el menú Reproducción): el volumen baja en 3 s, se detiene y el volumen
  vuelve a su sitio. MPD no tiene esa orden: lo hace Zebamp.
- **Calidad en la búsqueda** (Ctrl+F): columna con el códec y la calidad real
  de cada archivo (kbps, bits y frecuencia, leídos de su cabecera) y un punto
  de color: baja, media, alta, sin pérdida o alta resolución. Distingue las
  copias repetidas de una misma canción. Alt+Q o el menú contextual abren su
  espectrograma.

- En la búsqueda, una palabra como `.flac` o `.mp3` filtra por tipo de archivo
  (antes era texto: `.flac` también encontraba MP3 de carpetas como
  `DJ.Flacon`).

- **Karaoke** (Ctrl+Shift+Y, o la tecla Y sobre MilkDrop): la línea que se
  canta en grande con un barrido de color que sigue a la voz, y la siguiente
  debajo. Usa los tiempos por palabra de las letras LRC «mejoradas»
  (`<mm:ss.xx>`), que antes se descartaban; sin ellos avanza al ritmo del
  canto. ←/→ corrigen el desfase y se guarda por canción.
- **Detección del tempo (BPM)**, de los golpes (bombo, caja, platillos) y de
  la fase del compás, con el audio que ya usa el visualizador. Se muestra en
  el karaoke y en MilkDrop (tecla M). Solo trabaja mientras algo lo usa.
- MilkDrop: **cambiar de preset al ritmo**. Cumplido el tiempo, el cambio
  espera al primer golpe de un grupo de cuatro.
- **Detener después de esta canción** (Ctrl+V, como en Winamp, o clic
  derecho): usa el modo *single oneshot* de MPD. Se ve con un cuadradito en
  el botón de detener, «[se detiene al terminar]» en el título y una marca en
  la lista. Con Repetir encendido también para (MPD repetiría la canción): el
  repetir se aparta y vuelve solo al detenerse.
- **Indicador de repetición**: un «1» en la esquina del botón de repetir de
  los skins clásicos cuando MPD repite solo la canción (modo *single*); sin
  él, se repite toda la lista. Al pulsar R o el botón, el título dice el modo.
- MilkDrop: calidad **Automática** (la nueva opción por defecto). Mide cada
  fotograma y ajusta la resolución, y si no basta los fps, para que vaya
  fluido en cualquier equipo.

### Cambiado
- La curva del ecualizador es una línea suave en los skins HD (y con el
  suavizado Scale2x o el skin vectorial) en lugar de escalones de 1×.
- MilkDrop lee cada fotograma de la GPU sin esperarla (dos búferes PBO): la GPU
  dibuja el siguiente mientras se copia el anterior. En un equipo rápido la
  copia tarda entre un 25 % y un 60 % menos; en uno lento, además, la CPU ya
  no se queda parada esperando a la GPU.
- El analizador de espectro calcula sus columnas de una vez con numpy:
  ~220 → ~80 µs por fotograma, con el mismo resultado.

- La ventana de Preferencias se abre flotante (es un diálogo de la ventana
  principal); antes sway la colocaba en mosaico como una ventana más.
- Si Zebamp se cierra por un fallo en código nativo (projectM, el driver de
  la GPU, Qt), la pila de Python queda en `~/.cache/zebamp/fallos.log`.

### Corregido
- MilkDrop se queda quieto con la música en pausa o detenida (seguía
  animándose y cambiando de preset sin sonido); un cambio de preset pedido en
  pausa se ve igualmente. Sin dibujar, tampoco gasta GPU.
- Ritmo: la lectura ya no depende del volumen de MPD (a volumen bajo y alto
  daba tempos distintos), los ritmos con tresillos ya no se leen a 3/4 del
  tempo (elige entre los picos con una preferencia por tempos habituales:
  13 de 20 canciones iguales a aubio, antes 9) y el BPM no parpadea a
  «escuchando»: si no está seguro se muestra atenuado con «≈».
- Visualizador: al cerrar la captura de PipeWire, un `pw-record` que no
  salía a tiempo quedaba sin recoger; y un resultado tardío podía abrir la
  captura después de cerrar Zebamp.
- MilkDrop: las órdenes a projectM (siguiente preset, bloquear, título…) se
  ejecutan con su contexto OpenGL activo; antes podían llegar fuera de él.
- Zebamp podía cerrarse con un fallo (segmentation fault) al salir o al
  reiniciar MilkDrop si en ese momento se mostraba uno de los presets nativos
  de projectM (`lib*.so`).
- Una respuesta de error de lrclib.net (400/404) dejaba la conexión abierta.

## 1.0.0 - 2026-12-13

### Nuevo
- **Skins clásicos HD** (`.msz`): skins clásicos dibujados con 2 a 4 veces más
  píxeles y el mismo diseño. Se ven nítidos al doble de tamaño, sin el
  suavizado Scale2x.
- **Calidad del audio** (Alt+Q): espectrograma de la canción con veredicto.
  Detecta el corte de agudos que dejan los formatos con pérdida, así que
  distingue un FLAC auténtico de uno hecho a partir de un MP3, una alta
  resolución real de un CD ampliado y un MP3 «de 320» que suena como 128.

### Arreglado
- La información del archivo (Alt+3) muestra ahora la misma carátula que la
  notificación y la ventana de carátula (antes solo la que daba MPD), y ofrece
  **Buscar carátula en Internet** o **buscar otra** si la descargada no es.
- La ventana «Calidad del audio» se cierra con Esc también cuando se abre
  desde un menú (el teclado volvía al reproductor al cerrarse el menú).
- Pistas de hojas CUE (`álbum.cue/track0004`): la carátula se busca en la
  carpeta donde está el `.cue`.
- Carpetas con escaneos del disco («…-Back.png», «…-Gatefold.png»…): se
  elige la portada por nombre y forma, no el archivo más grande (que podía
  ser un desplegable imposible de abrir), y se guarda una vez por álbum.
- El visualizador ya no se queda muerto al arrancar: espera a que MPD tenga
  formato de audio y comprueba que la captura de PipeWire quedó enlazada (si
  no, la relanza).

### Conocido
- No probado aún en Hyprland (sí en sway).

## 1.0.0rc2 - 2026-11-12

### Nuevo
- **Listas inteligentes**: listas por reglas (género, valoración, veces
  escuchada, año, duración, días sin escucharla…) que se mantienen solas, con
  su editor en la biblioteca.
- **Scrobbling** a ListenBrainz y Last.fm (apagado por defecto); las escuchas
  se guardan sin conexión y se envían después.
- **Ventana de carátula** para los skins clásicos (Ctrl+Shift+A), acoplable y
  redimensionable.
- **Temporizador de apagado**: pausa en N minutos o al terminar el álbum.
- **Perfiles de servidor MPD** para cambiar de servidor desde el menú.
- **Interfaz y ayuda en inglés** (Opciones › Idioma, `--lang en`); el español
  sigue siendo el idioma por defecto.
- **MilkDrop en la pestaña de visualización** de los skins modernos (Bento,
  Big Bento).
- Soltar archivos sobre la ventana principal, el ecualizador o las letras los
  reproduce; un skin soltado se instala.
- Paquete para Arch Linux (`packaging/PKGBUILD`) y pruebas automáticas en
  GitHub con cada cambio.
- Soporte experimental de **Hyprland** (`hyprctl`) y modo genérico para otros
  compositores; el código que habla con el compositor vive ahora en
  `zebamp/compositor.py`.

- **Carátulas de Internet** para la música que no trae ninguna: identificador
  de MusicBrainz de las etiquetas, o artista + álbum (o artista + título +
  duración) en MusicBrainz, Deezer e iTunes, aceptando solo coincidencias
  estrictas. Se puede rechazar una carátula equivocada.
- **Canciones sin etiquetas**: se usa el nombre del archivo («Artista -
  Título») y, con una clave de AcoustID, se **reconocen por su sonido**
  (huella de audio con `fpcalc`): para la carátula y, desde la ventana de
  información, para proponer las etiquetas.
- Detector de atascos: si MPD está en «play» sin avanzar, guarda un
  diagnóstico del audio en `~/.cache/zebamp/atascos/`.

### Arreglado
- Al mover la ventana principal a 2x o 3x, una ventana pegada (letras, lista)
  podía quedar 1 px desfasada y dejar de moverse con el grupo.
- Ctrl+Shift+A ya no selecciona toda la lista.

### Interno
- Las ventanas de letras y carátula comparten el marco (`ui/genpanel.py`).
- El índice de la biblioteca guarda el año (se reconstruye una vez).
- 185 pruebas automáticas (eran 70).

### Pendiente antes de la 1.0.0
- El reconocimiento por sonido (AcoustID) está probado con respuestas
  simuladas; falta confirmarlo con el servicio real.
- Hyprland: escrito y con pruebas de datos, sin probar en un equipo real.
- Atascos esporádicos al dar «play» (MPD en reproducción sin avanzar): causa
  sin identificar; esta versión guarda un diagnóstico cuando ocurre.

## 1.0.0rc1 - 2026-11-08

Primer candidato a versión. Todo es nuevo; este resumen agrupa lo que incluye.

### Reproductor
- Cliente de MPD con el manejo de Winamp: transporte, posición, volumen,
  balance, aleatorio, repetir (no / lista / pista), consumir, parar tras la
  pista, fundido, MixRamp y ReplayGain.
- «A continuación» que funciona también con el aleatorio activado (prioridades
  de MPD).
- Búsqueda instantánea en toda la biblioteca (probada con 107 000 canciones);
  atajo global en sway (Super+Shift+S, `zebamp --buscar`).
- Biblioteca de medios con vistas inteligentes (más escuchadas, mejor
  valoradas, recientes), valoraciones y estadísticas en los stickers de MPD.
- Radio por Internet (radio-browser.info), marcadores, editor de etiquetas con
  confirmación, salidas de audio de MPD.

### Skins
- Skins clásicos `.wsz` con todos sus bitmaps, regiones, cursores y colores;
  ampliación Scale2x/Scale3x sin pixelado.
- Skin interno «Zebamp» original, vectorial y nítido a cualquier tamaño.
- Skins modernos `.wal` (Winamp 3/5) con su máquina virtual MAKI: Winamp
  Modern, Bento, Big Bento y otros; temas de color de Winamp 5.
- Ventanas sueltas con imán que recuerdan su posición, también entre dos
  monitores; un clic nunca las cambia de pantalla.
- kbps y kHz completos para audio de alta resolución (1411 kbps, 192 kHz) y
  tooltip con el formato.

### Letras
- Ventana de letras con el aspecto del skin clásico, acoplable con imán.
- Fuentes por orden: `.lrc` junto a la canción, etiquetas del archivo,
  LRCLIB eligiendo la versión de duración más parecida.
- Ajuste automático de velocidad para versiones aceleradas; Mayús+clic en una
  línea para sincronizar a mano (desfase y velocidad), guardado por canción.

### Visualización
- Espectro y osciloscopio a la velocidad configurada; convive con ncmpcpp
  (captura de PipeWire si el fifo está ocupado).
- MilkDrop con projectM y su ventana de configuración; presets al azar.

### Escritorio
- MPRIS (teclas multimedia, playerctl, waybar), bandeja del sistema,
  notificaciones con carátula, asociaciones de archivos.
- Ecualizador de 10 bandas como filtro de PipeWire; cerrar Zebamp no corta la
  música.
- Ayuda integrada completa (F1 en cada ventana abre su sección).

### Calidad
- 70 pruebas automáticas (con un MPD privado, nunca el del usuario) y pruebas
  de estrés con miles de acciones aleatorias.
- Normas de código en `pyproject.toml` (`uvx ruff check .`) y guía de
  arquitectura en `docs/ARQUITECTURA.md`.
- Consumo medido: 0,1–0,4 % de CPU en reposo u oculto; 3–3,5 % (clásico) y
  6,3 % (Big Bento) con visualización. Los visualizadores ocultos de los skins
  modernos ya no se repintan.

### Limitaciones conocidas
- Compatibilidad parcial con skins modernos que dependen de componentes
  internos de Winamp (vídeo, AVS, navegador, librería Freeform).
- «Siempre visible» no tiene efecto en Wayland.
- Probado en Arch Linux con sway; en otros escritorios Wayland o en X11 la
  colocación de ventanas puede diferir.

