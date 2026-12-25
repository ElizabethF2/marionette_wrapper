from marionette_driver.marionette import Marionette, ActionSequence, errors
from marionette_driver.by import By
from marionette_driver.keys import Keys
from marionette_driver import errors
import time, os, signal, socket, json

DEFAULT_MARIONETTE_PORT = 2828

_PASSTHROUGH_FUNCS = (
  'navigate', 'execute_script', 'get_url', 'find_element', 'find_elements',
  'get_cookies', 'delete_all_cookies', 'switch_to_alert', 'page_source',
)

DEFAULT_INTERVAL = 0.2

_cached_clients = {}
_cached_procs = {}

class Timeout(Exception):
  pass

class ClientWrapper(object):
  def __init__(self, client, port):
    self.client = client
    self.port = port

  def __getattr__(self, name):
    return getattr(self.client, name)

  def try_find_elements(self, selector):
    return self.find_elements(By.CSS_SELECTOR, selector)

  def try_find_element(self, selector, offset = 0):
    elements = self.try_find_elements(selector)
    if len(elements) > offset:
      try:
        return elements[offset]
      except KeyError:
        pass

  def wait_for_elements(self, selector, interval=DEFAULT_INTERVAL, min_count=1, visible=True, timeout=None, except_on_timeout=False):
    if timeout:
      start = time.time()
    while True:
      elements = self.try_find_elements(selector)
      if visible:
        try:
          elements = list(filter(lambda e: e.is_displayed(), elements))
        except errors.StaleElementException:
          continue
      if len(elements) >= min_count:
        return elements
      if timeout and (time.time()-start) >= timeout:
        if except_on_timeout:
          raise Timeout()
        else:
          return None
      time.sleep(interval)

  def wait_for_element(self, selector, interval=DEFAULT_INTERVAL, visible=True, timeout=None, except_on_timeout=False):
    elems = self.wait_for_elements(selector, interval=interval, visible=visible, timeout=timeout, except_on_timeout=except_on_timeout)
    if not elems and not except_on_timeout:
      return None
    return elems[0]

  def try_find_elements_with_text(self, selector, text):
    elements = []
    for e in self.try_find_elements(selector):
      try:
        if e.text == text or (type(text) != str and e.text in text):
          elements.append(e)
      except errors.StaleElementException:
        pass
    return elements

  def try_find_element_with_text(self, selector, text, offset=0):
    try:
      return self.try_find_elements_with_text(selector, text)[offset]
    except IndexError:
      return None

  def wait_for_elements_with_text(self, selector, text, min_count=1, interval=DEFAULT_INTERVAL, visible=True, timeout=None, except_on_timeout=False):
    if timeout:
      start = time.time()
    while True:
      elements = self.try_find_elements_with_text(selector, text)
      if visible:
        try:
          elements = list(filter(lambda e: e.is_displayed(), elements))
        except errors.StaleElementException:
          continue
      if len(elements) >= min_count:
        return elements
      if timeout and (time.time()-start) >= timeout:
        if except_on_timeout:
          raise Timeout()
        else:
          return None
      time.sleep(interval)

  def wait_for_element_with_text(self, selector, text, offset=0, interval=DEFAULT_INTERVAL, timeout=None, except_on_timeout=False):
    elems = self.wait_for_elements_with_text(selector, text, min_count=offset+1, interval=interval, timeout=timeout, except_on_timeout=except_on_timeout)
    if not elems and not except_on_timeout:
      return None
    return elems[offset]

  def enter_text_in_box(self, text, selector):
    self.client.find_element(By.CSS_SELECTOR, selector).click()
    self.send_keys(text)

  def send_keys(self, keys):
    ActionSequence(self.client, "key", '').send_keys(keys).perform()

  def quit(self, sig = None):
    if sig is None:
      sig = getattr(signal, 'CTRL_C_EVENT', signal.SIGHUP)
    last = None
    while True:
      try:
        current = self.client.current_window_handle
      except (OSError, errors.MarionetteException) as exc:
        os.kill(self.client.process_id, sig)
        break
      if current == last:
        os.kill(self.client.process_id, sig)
        break
      last = current
      self.client.close()
    _cached_clients.pop(self.port)
    if proc := _cached_procs.pop(self.port, None):
      proc.wait()
    else:
      while True:
        time.sleep(DEFAULT_INTERVAL)
        try:
          os.kill(self.client.process_id, sig)
        except (ProcessLookupError, OSError):
          break
    # try:
    #   with open('/proc/' + str(self.client.process_id) + '/stat', 'r') as f:
    #     ppid = int(f.read().split()[3])
    # except (OSError, IndexError, ValueError):
    #   ppid = None
    while os.path.isdir('/proc/' + str(self.client.process_id)):
      time.sleep(DEFAULT_INTERVAL)
    # while ppid and os.path.isdir('/proc/' + str(ppid)):
    #   time.sleep(DEFAULT_INTERVAL)
    # time.sleep(15) # HACK HACK HACK

  def is_tor(self):
    # _CLIENT.navigate('https://check.torproject.org/')
    # assert _CLIENT.execute_script('return (document.querySelector(".on").innerText == "Congratulations. This browser is configured to use Tor.");')
    self.navigate('https://duckduckgogg42xjoc72x3sjasowoarfbgcmvfimaftt6twagswzczad.onion/')
    return self.execute_script('return document.title.startsWith("DuckDuckGo");')

  def get_json_from_page_source(self, source):
    return source[source.index('<div id="json">')+15:source.rindex('</div></div>')]

  def get_json(self, url):
    self.navigate(url)
    try:
      return json.loads(self.get_json_from_page_source(self.page_source))
    except ValueError:
      self.wait_for_element('#rawdata-tab').click()
      return json.loads(self.wait_for_element('.data').text)

  def navigate(self, url, interval=DEFAULT_INTERVAL):
    while True:
      try:
        self.client.navigate(url)
        break
      except errors.TimeoutException:
        time.sleep(interval)

  def navigate_async(self, url, interval=DEFAULT_INTERVAL):
    eurl = json.dumps(url)
    self.execute_script(f'window.location={eurl};')


def start_firefox_with_marionette():
  import shutil, subprocess
  firefox = shutil.which('firefox')
  if not firefox:
    return None
  kwargs = {
    'stdout': subprocess.DEVNULL,
    'stderr': subprocess.DEVNULL,
    'stdin': subprocess.DEVNULL,
    'env': dict(os.environ) | {
      'MOZ_REMOTE_ALLOW_SYSTEM_ACCESS': '1',
      'MOZ_DISABLE_SAFE_MODE_KEY': '1',
      'MOZ_DISABLE_AUTO_SAFE_MODE': '1',
    },
  }
  if hasattr(subprocess, 'DETACHED_PROCESS'):
    kwargs['creationflags'] = subprocess.DETACHED_PROCESS
  else:
    kwargs['start_new_session'] = True
  return subprocess.Popen((
    firefox, '--marionette', '--remote-allow-system-access',
  ), **kwargs)

def _get_or_create_client_internal(port = DEFAULT_MARIONETTE_PORT,
                                   require_tor = None,
                                   auto_start_firefox = True,
                                   create = True):
  client = _cached_clients.get(port)
  if client is None:
    if not create:
      return None
    client = Marionette('localhost', port = port)
    _cached_clients[port] = client
  wrapped_client = ClientWrapper(client, port)
  if not client.session:
    error_shown = False
    while True:
      try:
        client.start_session()
        break
      except socket.timeout:
        if auto_start_firefox and port in _cached_procs:
          _cached_procs[port].terminate()
          # time.sleep(20) # HACK HACK HACK
        proc = start_firefox_with_marionette() if auto_start_firefox else None
        if proc:
          _cached_procs[port] = proc
        elif not proc and not error_shown:
          print('Please start a marionette enabled browser')
          error_shown = True

    client.set_pref('dom.webdriver.enabled', False)
    client.set_pref('useAutomationExtension', False)

    if require_tor is not None:
      assert require_tor == _WRAPPED_CLIENT.is_tor()

  return wrapped_client


def get_or_create_client(port = DEFAULT_MARIONETTE_PORT,
                         require_tor = None,
                         auto_start_firefox = True):
  return _get_or_create_client_internal(port = port,
                                        require_tor = require_tor,
                                        auto_start_firefox = auto_start_firefox,
                                        create = True)

def get_client(port = DEFAULT_MARIONETTE_PORT, require_tor = None):
  return _get_or_create_client_internal(port = port,
                                        require_tor = require_tor,
                                        create = False)

def ensure_client_stopped(port = DEFAULT_MARIONETTE_PORT, require_tor = None):
  client = get_client(port = port, require_tor = require_tor)
  if client:
    client.quit()

def restart_client(port = DEFAULT_MARIONETTE_PORT,
                   require_tor = None,
                   auto_start_firefox = True):
  ensure_client_stopped(port = port)
  if auto_start_firefox:
    _cached_procs[port] = start_firefox_with_marionette()
  return get_or_create_client(port = port,
                              require_tor = require_tor,
                              auto_start_firefox = auto_start_firefox)

class Session():
  def __init__(self,
               private = True,
               port = DEFAULT_MARIONETTE_PORT,
               close_on_exception = False,
               auto_start_firefox = True):
    while True:
      try:
        self.client = get_or_create_client(
          port = port,
          auto_start_firefox = auto_start_firefox
        )
        self.old_window_handle = self.client.current_window_handle
        break
      except errors.NoSuchWindowException:
        continue
    self.window = self.client.open('window', False, private)
    self.client.switch_to_window(self.window['handle'], False)
    self.close_on_exception = close_on_exception

  def __enter__(self):
    return self.client

  def __exit__(self, exc_type, exc_value, exc_traceback):
    if not exc_type or self.close_on_exception:
      self.client.switch_to_window(self.window['handle'], False)
      self.client.close()
      self.client.switch_to_window(self.old_window_handle, False)
