import machine
import dht
import time
import ssd1306
import network
import ujson
from umqtt.simple import MQTTClient

# ================= CONFIGURAÇÃO DO HARDWARE =================

# 1. OLED Display (SSD1306) via I2C (SCL=22, SDA=21)
i2c = machine.I2C(0, scl=machine.Pin(22), sda=machine.Pin(21))
oled = ssd1306.SSD1306_I2C(128, 64, i2c)

# 2. Sensores
dht_pin = machine.Pin(15)
sensor_dht = dht.DHT22(dht_pin)

ldr_pin = machine.ADC(machine.Pin(34))
ldr_pin.atten(machine.ADC.ATTN_11DB)

trig = machine.Pin(5, machine.Pin.OUT)
echo = machine.Pin(18, machine.Pin.IN)

pir = machine.Pin(19, machine.Pin.IN)

# 3. Atuadores
led_sala = machine.Pin(2, machine.Pin.OUT)
led_alarme = machine.Pin(12, machine.Pin.OUT)

servo_pin = machine.Pin(13)
servo = machine.PWM(servo_pin, freq=50)

# ================= VARIÁVEIS DE ESTADO E AUTOMAÇÃO =================

# Estados dos Atuadores
estado_led_sala = False
estado_led_alarme = False
angulo_servo = 0

# Flags de Controle Automático (Overridden por comandos MQTT/Web)
auto_luz = True
auto_alarme = True

# ================= CONFIGURAÇÕES DE REDE E MQTT =================

WIFI_SSID = "Wokwi-GUEST"
WIFI_PASS = ""

MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883
MQTT_CLIENT_ID = "esp32_smart_home"

# Tópicos (Baseados no seu RGM para evitar interferência com outros usuários)
TOPIC_SENSORES = b"smarthome/casa/sensores"
TOPIC_LUZ_SALA = b"smarthome/casa/luz_sala"
TOPIC_ALARME   = b"smarthome/casa/alarme"
TOPIC_PORTAO   = b"smarthome/casa/portao"
TOPIC_AUTO     = b"smarthome/casa/auto"

# ================= FUNÇÕES DO HARDWARE =================

def ler_distancia():
    trig.off()
    time.sleep_us(2)
    trig.on()
    time.sleep_us(10)
    trig.off()
    duracao = machine.time_pulse_us(echo, 1, 30000)
    if duracao < 0:
        return -1.0
    return (duracao * 0.0343) / 2

def definir_angulo_servo(angulo):
    global angulo_servo
    if angulo < 0: angulo = 0
    if angulo > 180: angulo = 180
    angulo_servo = angulo
    ns = 500000 + int((angulo / 180.0) * 2000000)
    servo.duty_ns(ns)

def atualizar_oled(temp, umid, luz, dist, presenca):
    try:
        oled.fill(0)
        oled.text("--- SMART HOME ---", 0, 0)
        
        if temp is not None:
            oled.text("T:{:.1f}C U:{:.0f}%".format(temp, umid), 0, 12)
        else:
            oled.text("DHT22: Erro", 0, 12)
            
        oled.text("Luz:{:.0f}% D:{:.0f}cm".format(luz, dist if dist >= 0 else 0), 0, 24)
        
        status_pir = "MOV!" if presenca == 1 else "OK"
        oled.text("Pres:{} Gate:{}deg".format(status_pir, angulo_servo), 0, 36)
        
        status_sala = "ON" if estado_led_sala else "OFF"
        status_alarme = "ALERTA" if estado_led_alarme else "OK"
        # A: Automático total | M: Pelo menos um atuador está sob controle manual
        modo = "A" if (auto_luz and auto_alarme) else "M"
        oled.text("L:{} Al:{} [{}]".format(status_sala, status_alarme, modo), 0, 48)
        
        oled.show()
    except Exception as e:
        print("Erro OLED:", e)

# ================= REDE E COMUNICAÇÃO MQTT =================

def conectar_wifi():
    oled.fill(0)
    oled.text("Conectando WiFi", 0, 10)
    oled.text("SSID: Wokwi", 0, 25)
    oled.show()
    
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(WIFI_SSID, WIFI_PASS)
    
    tentativas = 0
    while not wlan.isconnected() and tentativas < 20:
        print(".", end="")
        time.sleep(0.5)
        tentativas += 1
        
    if wlan.isconnected():
        ip = wlan.ifconfig()[0]
        print("\nWiFi Conectado. IP:", ip)
        oled.fill(0)
        oled.text("WiFi Conectado!", 0, 10)
        oled.text("IP: " + ip, 0, 25)
        oled.show()
        time.sleep(1.5)
    else:
        print("\nFalha na conexao WiFi.")
        oled.fill(0)
        oled.text("WiFi: Erro", 0, 20)
        oled.show()
        time.sleep(1.5)

def mqtt_callback(topic, msg):
    global estado_led_sala, estado_led_alarme, auto_luz, auto_alarme
    
    print("\n[MQTT] Msg Recebida: {} -> {}".format(topic, msg))
    
    # 1. Controle da Luz da Sala
    if topic == TOPIC_LUZ_SALA:
        auto_luz = False  # Desativa automação da luz ao receber comando manual
        if msg == b"ON":
            estado_led_sala = True
            led_sala.on()
        elif msg == b"OFF":
            estado_led_sala = False
            led_sala.off()
            
    # 2. Controle do Alarme
    elif topic == TOPIC_ALARME:
        auto_alarme = False  # Desativa automação do alarme ao receber comando manual
        if msg == b"ON":
            estado_led_alarme = True
            led_alarme.on()
        elif msg == b"OFF":
            estado_led_alarme = False
            led_alarme.off()
            
    # 3. Controle do Portão (Servo)
    elif topic == TOPIC_PORTAO:
        try:
            ang = int(msg)
            definir_angulo_servo(ang)
        except ValueError:
            print("Erro: angulo invalido recebido")
            
    # 4. Controle do Modo Automático
    elif topic == TOPIC_AUTO:
        if msg == b"ON":
            auto_luz = True
            auto_alarme = True
            print("Controle automatico ativado")
        elif msg == b"OFF":
            auto_luz = False
            auto_alarme = False
            print("Controle automatico desativado")

def conectar_mqtt():
    client = MQTTClient(MQTT_CLIENT_ID, MQTT_BROKER, port=MQTT_PORT)
    client.set_callback(mqtt_callback)
    
    oled.fill(0)
    oled.text("Conectando MQTT", 0, 10)
    oled.text("Broker: HiveMQ", 0, 25)
    oled.show()
    
    try:
        client.connect()
        print("Conectado ao Broker MQTT:", MQTT_BROKER)
        
        # Inscreve nos tópicos de controle (sub)
        client.subscribe(TOPIC_LUZ_SALA)
        client.subscribe(TOPIC_ALARME)
        client.subscribe(TOPIC_PORTAO)
        client.subscribe(TOPIC_AUTO)
        
        oled.fill(0)
        oled.text("MQTT Conectado!", 0, 20)
        oled.show()
        time.sleep(1)
        return client
    except Exception as e:
        print("Erro conexao MQTT:", e)
        oled.fill(0)
        oled.text("MQTT: Erro", 0, 20)
        oled.show()
        time.sleep(1)
        return None

# ================= EXECUÇÃO INICIAL =================

conectar_wifi()
client = conectar_mqtt()

# Posição inicial do servo
definir_angulo_servo(0)

last_publish = 0
publish_interval = 5  # Publica os dados em formato JSON a cada 5 segundos

# ================= LOOP PRINCIPAL =================

while True:
    # 1. Verifica se há mensagens MQTT pendentes
    if client is not None:
        try:
            client.check_msg()
        except OSError as e:
            print("Erro conexao socket, tentando reconectar...")
            client = conectar_mqtt()
            
    # 2. Leitura dos Sensores
    temp, umid = None, None
    try:
        sensor_dht.measure()
        temp = sensor_dht.temperature()
        umid = sensor_dht.humidity()
    except Exception as e:
        pass

    ldr_valor = ldr_pin.read()
    luminosidade = (ldr_valor / 4095) * 100
    
    dist = ler_distancia()
    presenca = pir.value()
    
    # 3. Lógica Automática (Se habilitada)
    if auto_luz:
        if luminosidade < 30.0:
            estado_led_sala = True
            led_sala.on()
        else:
            estado_led_sala = False
            led_sala.off()
            
    if auto_alarme:
        if presenca == 1 or (0 < dist < 50.0):
            estado_led_alarme = True
            led_alarme.on()
        else:
            estado_led_alarme = False
            led_alarme.off()
            
    # 4. Publicação dos Dados (a cada 5 segundos)
    now = time.time()
    if now - last_publish >= publish_interval:
        if client is not None:
            dados = {
                "temp": temp,
                "umid": umid,
                "luz": luminosidade,
                "dist": dist,
                "presenca": presenca,
                "luz_sala": "ON" if estado_led_sala else "OFF",
                "alarme": "ON" if estado_led_alarme else "OFF",
                "portao": angulo_servo,
                "auto": "ON" if (auto_luz and auto_alarme) else "OFF"
            }
            try:
                payload = ujson.dumps(dados)
                client.publish(TOPIC_SENSORES, payload)
                print("[MQTT] Publicado:", payload)
            except Exception as e:
                print("Erro ao publicar MQTT:", e)
        last_publish = now
        
    # 5. Atualiza o display OLED
    atualizar_oled(temp, umid, luminosidade, dist, presenca)
    
    time.sleep(0.1)  # Mantém o loop responsivo para comandos MQTT