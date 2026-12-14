extends Node3D
## SHARC hybrid view: Godot 4 (Forward+) over the same Cesium ion content as the CesiumJS preview.
##
## The 3D Tiles for Godot plugin (cesium-native) streams the photorealistic tiles (Google Photorealistic 3D Tiles,
## Cesium ion asset 2275207) with the user's ion token. On top of them this script draws the engine scene written by
## sharc/gui/core/godot_view.py: base-station sites and panels, the snapshot beams with their gain lobes, the UEs.
##
## Frames, from the plugin source (tag v1.0.1): an ECEF point P is drawn at A * (P - O) in Godot world coordinates,
## where A is a -90 degree rotation about X ((x, y, z) -> (x, z, -y), CesiumMathUtils::ecef_to_engine) and O is the
## CesiumGeoreference ECEF position. O is also the camera position the tileset uses to choose tiles, so the Godot
## camera stays at the world origin and moving the camera means moving O. GDScript floats are 64-bit but Vector3 is
## 32-bit, so differences of ECEF coordinates are taken in floats before they become vectors.
##
## Command line, after "--": --scene <scene.json> [--port <n>] [--shot <file.png> --shot-after <seconds>]
## The Cesium ion token comes from the SHARC_ION_TOKEN environment variable, never from the command line. The plugin
## keeps a copy in user://cache/ion_session.dat; it is deleted when this view closes.

const A := Basis(Vector3(1, 0, 0), Vector3(0, 0, -1), Vector3(0, 1, 0))   # ECEF -> Godot world axes
const TOKEN_CACHE := "user://cache/ion_session.dat"

var globe: CesiumGeoreference
var tileset: Cesium3DTileset                # first tileset of the current base map
var tilesets: Array = []                    # all tilesets of the current base map
var basemap := "photo"
var max_sse := 8.0
var ion_ready := false
var cam: Camera3D
var sun: DirectionalLight3D
var env: Environment
var overlay: Node3D
var ref_ecef: Array = [0.0, 0.0, 0.0]      # reference point of the engine scene, ECEF [m] (64-bit floats)
var enu_to_ecef := Basis()                  # columns: east, north, up at the reference, in ECEF
var origin_ecef: Array = [0.0, 0.0, 0.0]   # current CesiumGeoreference position = camera position
var args := {}
var peer := StreamPeerTCP.new()
var inbox := ""
var started_ms := 0
var shot_taken := false
# Orbit camera (--orbit, used when the view sits inside the Preview tab: the mouse reaches Godot, not CesiumJS).
# The target is an ENU offset [m] from the reference, heading is degrees clockwise from north, pitch is degrees below
# the horizon.
var orbit := false
var orbit_target := Vector3.ZERO
var orbit_heading := 0.0
var orbit_pitch := 45.0
var orbit_range := 1500.0
var orbit_home := {}
var t_target := Vector3.ZERO                # wanted values: the camera eases towards them (inertia, as in a flight sim)
var t_heading := 0.0
var t_pitch := 45.0
var t_range := 1500.0
var fresnel_group: Node3D
var fresnel_exag := 1.0                     # F cycles 8, 1 (true scale), 25: at city scale the true zone is a few metres
var cine := false                           # C: slow cinematic orbit that keeps going until the user touches the mouse
var cine_t := 0.0
var ground_h := 0.0                          # height of the ground above the reference altitude, measured on the tiles
var ground_ok := false
var ground_next_ms := 0
const GROUND_LAYER := 1 << 19
var hud: Label
var specs_panel: PanelContainer
var menu: PopupMenu
var credit: Control
var rmb_moved := 0.0
var hud_help: Label
var hud_help_until_ms := 0
var help_open := false
var hud_next_ms := 0
var fresnel_on := true                      # L; the zones also fade out when the camera is far (a haze at city scale)
var dof_attrs: CameraAttributesPractical
var heat_layers: Array = []                 # engine ground maps (PNG textures), Y cycles off / each quantity
var heat_idx := -1
var heat_node: MeshInstance3D
var heat_textures: Array = []
var legend_panel: PanelContainer
var left_column: VBoxContainer
var contrib_panel: PanelContainer
var link_card_data: Array = []
var link_panel: PanelContainer
var link_mark: MeshInstance3D
var lmb_moved := 0.0
var style_next_ms := 0
var pick_demo := -1
var layers_panel: PanelContainer
var cards_on := false
var layer_checks := {}
var plots_panel: PanelContainer
var ground_tries := 0


func _ready() -> void:
	started_ms = Time.get_ticks_msec()
	args = _parse_args(OS.get_cmdline_user_args())
	var scene := _read_json(str(args.get("scene", "")))
	ref_ecef = scene.get("reference_ecef", ref_ecef)
	enu_to_ecef = _basis(scene.get("enu_to_ecef", [[1, 0, 0], [0, 1, 0], [0, 0, 1]]))
	_build_globe(scene.get("reference", {}), int(scene.get("ion_asset", 2275207)), float(scene.get("max_sse", 8.0)))
	_build_world(scene.get("sun", {}))
	overlay = Node3D.new()
	overlay.name = "EngineScene"
	add_child(overlay)
	_build_overlay(scene)
	orbit = args.has("orbit")
	if scene.has("camera"):
		apply_camera(scene["camera"])
		if orbit:
			_orbit_from_pose(scene["camera"])
	if args.has("basemap"):
		_set_basemap(str(args["basemap"]))
	_build_hud()
	_build_specs(scene.get("specs", []))
	_build_panels(scene)
	_build_menu()
	cards_on = args.has("cards")                                    # the controls are in the View tab of the window
	if not cards_on:
		for c in [specs_panel, contrib_panel, plots_panel, layers_panel]:
			if c != null:
				c.visible = false
		if hud != null and hud.get_meta("panel", null) != null:
			(hud.get_meta("panel") as Control).visible = false
	if args.has("heat") and not heat_layers.is_empty():            # captures: --heat <index of the quantity>
		heat_idx = clampi(int(args["heat"]), 0, heat_layers.size() - 1)
		_show_heat()
	if args.has("pick"):                                           # captures: --pick <index of the link>
		pick_demo = int(args["pick"])
	if args.has("selftest") and fresnel_group != null:
		_fresnel_selftest()
	if args.has("port"):
		peer.connect_to_host("127.0.0.1", int(args["port"]))
	print("SHARC hybrid view ready: ", scene.get("models", []).size(), " models, ",
		scene.get("segments", []).size(), " beams, ", scene.get("points", []).size(), " points")


func _process(delta: float) -> void:
	_poll_socket()
	if orbit:
		_step_orbit(delta)
	for ts in tilesets:                                          # view direction in ECEF; position = georeference
		(ts as Cesium3DTileset).update_tileset(globe.get_tx_engine_to_ecef() * cam.global_transform)
	if pick_demo >= 0 and Time.get_ticks_msec() - started_ms > 12000 and not link_card_data.is_empty():
		var lk: Dictionary = link_card_data[mini(pick_demo, link_card_data.size() - 1)]
		pick_demo = -1
		var mid := overlay.to_global((_vec(lk["a"]) + _vec(lk["b"])) * 0.5)
		_pick_link(cam.unproject_position(mid))
	if args.has("shot") and not shot_taken:
		_maybe_shot()
	if basemap != "photo" and Time.get_ticks_msec() >= style_next_ms:
		style_next_ms = Time.get_ticks_msec() + 1000
		_style_tiles()
	if tileset != null and not ground_ok and Time.get_ticks_msec() >= ground_next_ms:
		ground_next_ms = Time.get_ticks_msec() + 1000
		_measure_ground()
	if hud != null and Time.get_ticks_msec() >= hud_next_ms:
		hud_next_ms = Time.get_ticks_msec() + 500
		_update_hud()


func _exit_tree() -> void:
	_forget_token()


# ---------------------------------------------------------------------------------------------- Cesium
func _build_globe(ref: Dictionary, asset_id: int, max_sse_in: float) -> void:
	globe = CesiumGeoreference.new()
	globe.name = "CesiumGeoreference"
	add_child(globe)
	globe.origin_type = 0                                        # Cartographic origin
	globe.latitude = float(ref.get("lat_deg", 0.0))
	globe.longitude = float(ref.get("lon_deg", 0.0))
	globe.altitude = float(ref.get("alt_m", 0.0)) + 500.0
	globe.global_rotation_degrees = Vector3(-90, 0, 0)          # as the plugin's own asset builder
	var token := OS.get_environment("SHARC_ION_TOKEN")
	if token == "":
		push_warning("SHARC: no Cesium ion token (SHARC_ION_TOKEN): engine scene only, no photorealistic tiles")
	else:
		var config := CesiumGDConfig.new()                       # the tileset reads the token through it
		config.name = "CesiumGDConfig"
		add_child(config)
		config.accessToken = token                               # the extension also writes TOKEN_CACHE
		ion_ready = true
		max_sse = max_sse_in
		_set_basemap("photo", asset_id)
	cam = Camera3D.new()
	cam.name = "Camera"
	cam.near = 2.0                                               # near/far of 6e7 made the projection singular in float32
	cam.far = 2.0e6                                              # (prepare_camera errors, empty brown view, crash)
	add_child(cam)
	cam.current = true


const BASEMAPS := {
	"photo": {"title": "Photorealistic 3D (Google)", "assets": [2275207]},
	"osm": {"title": "World terrain + OSM buildings", "assets": [1, 96188]},
	"terrain": {"title": "World terrain (Cesium)", "assets": [1]},
}


func _set_basemap(mode: String, photo_asset: int = 2275207) -> void:
	## One or more Cesium ion tilesets under the georeference. The engine scene does not depend on which one is shown.
	if not ion_ready or not BASEMAPS.has(mode):
		return
	for t in tilesets:
		(t as Node).queue_free()
	tilesets.clear()
	tileset = null
	basemap = mode
	var ids: Array = BASEMAPS[mode]["assets"].duplicate()
	if mode == "photo":
		ids = [photo_asset]
	for id in ids:
		var ts := Cesium3DTileset.new()
		ts.name = "Cesium3DTileset_%d" % int(id)
		ts.data_source = 0                                       # From Cesium Ion
		ts.ion_asset_id = int(id)
		ts.maximum_screen_space_error = max_sse
		globe.add_child(ts)
		ts.rotation_degrees = Vector3(90, 0, 0)
		tilesets.append(ts)
	tileset = tilesets[0]
	ground_h = 0.0
	ground_ok = false
	ground_tries = 0
	ground_next_ms = 0
	if overlay != null:
		_place_overlay()


func apply_camera(pose: Dictionary) -> void:
	## pose: {"o": ECEF position [m], "d"/"u"/"r": view direction, up and right in ECEF, "fovy_deg": vertical FOV}
	var o: Array = pose["o"]
	origin_ecef = [float(o[0]), float(o[1]), float(o[2])]
	globe.ecefX = origin_ecef[0]
	globe.ecefY = origin_ecef[1]
	globe.ecefZ = origin_ecef[2]
	var d := A * _vec(pose["d"])
	var u := A * _vec(pose["u"])
	var r := A * _vec(pose["r"])
	cam.global_transform = Transform3D(Basis(r, u, -d).orthonormalized(), Vector3.ZERO)
	if pose.has("fovy_deg"):
		cam.fov = float(pose["fovy_deg"])
	_place_overlay()


func _place_overlay() -> void:
	## Overlay children use ENU coordinates [m] around the reference: world = A * (ref + R * enu - O).
	var dx: float = float(ref_ecef[0]) - float(origin_ecef[0])
	var dy: float = float(ref_ecef[1]) - float(origin_ecef[1])
	var dz: float = float(ref_ecef[2]) - float(origin_ecef[2])
	overlay.global_transform = Transform3D(A * enu_to_ecef, A * Vector3(dx, dy, dz) + (A * enu_to_ecef) * Vector3(0, 0, ground_h))
	var up := (A * enu_to_ecef) * Vector3(0, 0, 1)
	env.sky_rotation = _basis_y_to(up).get_euler()               # horizon of the sky on the local horizon


# ---------------------------------------------------------------------------------------------- orbit camera
func _orbit_from_pose(pose: Dictionary) -> void:
	## Start the orbit where the scene camera is: it looks at the reference point.
	var o: Array = pose["o"]
	var rel := Vector3(float(o[0]) - float(ref_ecef[0]), float(o[1]) - float(ref_ecef[1]), float(o[2]) - float(ref_ecef[2]))
	var cam_enu := enu_to_ecef.transposed() * rel
	var dir := enu_to_ecef.transposed() * _vec(pose["d"])
	orbit_target = Vector3.ZERO
	orbit_range = float(args["range"]) if args.has("range") else maxf(cam_enu.length(), 50.0)   # --range: for captures
	orbit_heading = rad_to_deg(atan2(dir.x, dir.y))
	orbit_pitch = clampf(rad_to_deg(asin(clampf(-dir.z, -1.0, 1.0))), 3.0, 89.0)
	orbit_home = {"t": orbit_target, "r": orbit_range, "h": orbit_heading, "p": orbit_pitch}
	t_target = orbit_target
	t_range = orbit_range
	t_heading = orbit_heading
	t_pitch = orbit_pitch
	_apply_orbit()


func _step_orbit(delta: float) -> void:
	if cine:
		cine_t += delta
		t_heading = fposmod(t_heading + 4.0 * delta, 360.0)
		t_pitch = 27.0 + 9.0 * sin(cine_t * 0.12)
		t_range = float(orbit_home.get("r", 1500.0)) * (0.55 + 0.12 * sin(cine_t * 0.08))
	var k := 1.0 - exp(-5.0 * delta)
	var dh := fposmod(t_heading - orbit_heading + 180.0, 360.0) - 180.0
	orbit_heading = fposmod(orbit_heading + dh * k, 360.0)
	orbit_pitch += (t_pitch - orbit_pitch) * k
	orbit_range *= pow(t_range / orbit_range, k)
	orbit_target = orbit_target.lerp(t_target, k)
	if absf(dh) > 0.001 or absf(t_pitch - orbit_pitch) > 0.001 or absf(t_range / orbit_range - 1.0) > 0.0005 \
			or orbit_target.distance_to(t_target) > 0.01:
		_apply_orbit()


func _apply_orbit() -> void:
	var h := deg_to_rad(orbit_heading)
	var p := deg_to_rad(orbit_pitch)
	var dir := Vector3(sin(h) * cos(p), cos(h) * cos(p), -sin(p))
	var up := Vector3(sin(h) * sin(p), cos(h) * sin(p), cos(p))
	var cam_enu := orbit_target - orbit_range * dir
	var o_off := enu_to_ecef * cam_enu
	var d := enu_to_ecef * dir
	var u := enu_to_ecef * up
	var r := d.cross(u)
	env.fog_density = 0.07 / maxf(orbit_range, 200.0)           # ~7 % haze at the target, more towards the horizon
	if dof_attrs != null:                                        # blur only what lies well behind the target
		dof_attrs.dof_blur_far_distance = maxf(orbit_range * 2.5, 1500.0)
		dof_attrs.dof_blur_far_transition = maxf(orbit_range * 2.5, 1500.0)
	if fresnel_group != null:
		fresnel_group.visible = fresnel_on and orbit_range < 2000.0
		if layer_checks.has("fresnel") and (layer_checks["fresnel"] as CheckBox).button_pressed != fresnel_on:
			(layer_checks["fresnel"] as CheckBox).set_pressed_no_signal(fresnel_on)
	apply_camera({
		"o": [float(ref_ecef[0]) + o_off.x, float(ref_ecef[1]) + o_off.y, float(ref_ecef[2]) + o_off.z],
		"d": [d.x, d.y, d.z], "u": [u.x, u.y, u.z], "r": [r.x, r.y, r.z],
	})


func _unhandled_input(event: InputEvent) -> void:
	if not orbit:
		return
	if event is InputEventMouseMotion:
		var mm := event as InputEventMouseMotion
		if mm.button_mask & MOUSE_BUTTON_MASK_LEFT:
			cine = false
			lmb_moved += mm.relative.length()
			t_heading = fposmod(t_heading + mm.relative.x * 0.25, 360.0)
			t_pitch = clampf(t_pitch + mm.relative.y * 0.2, 3.0, 89.0)
		elif mm.button_mask & (MOUSE_BUTTON_MASK_RIGHT | MOUSE_BUTTON_MASK_MIDDLE):
			cine = false
			rmb_moved += mm.relative.length()
			var h := deg_to_rad(t_heading)
			var right := Vector3(cos(h), -sin(h), 0.0)
			var fwd := Vector3(sin(h), cos(h), 0.0)
			var k := t_range * 0.0015
			t_target += (-right * mm.relative.x + fwd * mm.relative.y) * k
	elif event is InputEventMouseButton:
		var mb := event as InputEventMouseButton
		if mb.button_index == MOUSE_BUTTON_LEFT:
			if mb.pressed:
				lmb_moved = 0.0
			elif lmb_moved < 4.0:
				_pick_link(mb.position)
		if mb.button_index == MOUSE_BUTTON_RIGHT:
			if mb.pressed:
				rmb_moved = 0.0
			elif rmb_moved < 4.0 and menu != null:
				_open_menu(mb.position)
		if mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_UP:
			t_range = maxf(t_range * 0.85, 30.0)
		elif mb.pressed and mb.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			t_range = minf(t_range * 1.18, 1.0e6)
	elif event is InputEventKey and (event as InputEventKey).pressed:
		var key := (event as InputEventKey).keycode
		if key == KEY_R and not orbit_home.is_empty():
			cine = false
			t_target = orbit_home["t"]
			t_range = orbit_home["r"]
			t_heading = orbit_home["h"]
			t_pitch = orbit_home["p"]
		elif key == KEY_C:
			cine = not cine
			cine_t = 0.0
		elif key == KEY_M:
			_cycle_basemap()
		elif key == KEY_I and specs_panel != null:
			specs_panel.visible = not specs_panel.visible
		elif key == KEY_P:
			_save_screenshot()
		elif key == KEY_H:
			help_open = not help_open
			hud_help_until_ms = 0
			_update_hud()
		elif key == KEY_F and fresnel_group != null:
			_set_fresnel_exaggeration({1.0: 4.0, 4.0: 25.0}.get(fresnel_exag, 1.0))
		elif key == KEY_L and fresnel_group != null:
			fresnel_on = not fresnel_on
		elif key == KEY_Y:
			_cycle_heat()
		elif key == KEY_G and plots_panel != null:
			plots_panel.visible = not plots_panel.visible
		elif key == KEY_B and contrib_panel != null:
			contrib_panel.visible = not contrib_panel.visible



# ---------------------------------------------------------------------------------------------- panels, heat map, links
func _plain_card() -> StyleBoxFlat:
	var s := _card_style()
	s.bg_color = Color(0.05, 0.07, 0.10, 0.62)
	return s


func _label(text: String, size: int, color: Color) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_color", color)
	return l


func _apply_ui(msg: Dictionary) -> void:
	## Commands of the View tab of the SHARC window (the controls live there, not on the 3D screen).
	match str(msg.get("cmd", "")):
		"layer":
			var key := str(msg.get("key", ""))
			var on := bool(msg.get("on", true))
			if layer_checks.has(key):
				(layer_checks[key] as CheckBox).button_pressed = on          # toggled signal applies it
			else:
				_set_layer(key, on)
		"panel":
			var panel: Control = {"specs": specs_panel, "contrib": contrib_panel, "plots": plots_panel,
					"layers": layers_panel}.get(str(msg.get("name", "")))
			if panel != null:
				panel.visible = bool(msg.get("on", true))
		"heat":
			heat_idx = clampi(int(msg.get("idx", -1)), -1, heat_layers.size() - 1)
			if not heat_layers.is_empty():
				_show_heat()
		"fresnel_scale":
			_set_fresnel_exaggeration(float(msg.get("k", 1.0)))
		"basemap":
			_set_basemap(str(msg.get("mode", "photo")))
		"cine":
			cine = bool(msg.get("on", false))
			cine_t = 0.0
		"reset":
			_reset_view()
		"shot":
			_save_screenshot()


func _header(text: String, box: Control, size: int = 11) -> Label:
	## Card title that folds the rest of its card away when clicked (the cards cover the view otherwise).
	var l := _label("-  " + text.to_upper(), size, Color(0.30, 0.78, 1.0, 0.95))
	l.mouse_filter = Control.MOUSE_FILTER_STOP
	l.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	l.tooltip_text = "Click to fold or unfold"
	l.gui_input.connect(func(e: InputEvent) -> void:
		if e is InputEventMouseButton and e.pressed and e.button_index == MOUSE_BUTTON_LEFT:
			var closed := not bool(l.get_meta("closed", false))
			l.set_meta("closed", closed)
			l.text = ("+  " if closed else "-  ") + text.to_upper()
			var after := false
			for c in box.get_children():
				if c == l:
					after = true
				elif after:
					(c as Control).visible = not closed
	)
	return l


func _build_panels(scene: Dictionary) -> void:
	var layer := CanvasLayer.new()
	layer.name = "PanelsLayer"
	add_child(layer)
	left_column = VBoxContainer.new()
	left_column.position = Vector2(14, 78)
	left_column.add_theme_constant_override("separation", 8)
	layer.add_child(left_column)
	_build_layers()
	_build_contrib(scene.get("contrib", {}))
	link_panel = PanelContainer.new()
	link_panel.add_theme_stylebox_override("panel", _plain_card())
	link_panel.visible = false
	left_column.add_child(link_panel)
	if str(scene.get("plots_png", "")) != "":
		var pimg := Image.load_from_file(str(scene["plots_png"]))
		if pimg != null:
			plots_panel = PanelContainer.new()
			plots_panel.add_theme_stylebox_override("panel", _plain_card())
			var ptex := TextureRect.new()
			ptex.texture = ImageTexture.create_from_image(pimg)
			ptex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
			ptex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
			ptex.set_meta("aspect", float(pimg.get_width()) / float(pimg.get_height()))
			var pbox := VBoxContainer.new()
			pbox.add_theme_constant_override("separation", 4)
			plots_panel.add_child(pbox)
			pbox.add_child(_header("Engine plots (also in the Plots dock)", pbox))
			pbox.add_child(ptex)
			plots_panel.set_meta("tex", ptex)
			plots_panel.visible = false                 # the Plots dock under the view shows the same figures
			layer.add_child(plots_panel)
	link_card_data = scene.get("links", [])
	heat_layers = scene.get("heat", [])
	if not heat_layers.is_empty():
		_build_heat()
		legend_panel = PanelContainer.new()
		legend_panel.add_theme_stylebox_override("panel", _plain_card())
		legend_panel.visible = false
		layer.add_child(legend_panel)


func _build_layers() -> void:
	## Switches for what the engine draws: stations, antenna gain lobes, beams, UEs and the first Fresnel zones.
	var panel := PanelContainer.new()
	layers_panel = panel
	panel.add_theme_stylebox_override("panel", _plain_card())
	left_column.add_child(panel)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 1)
	panel.add_child(box)
	box.add_child(_header("Layers", box))
	for item in [["lyr_bs", "Base stations"], ["lyr_lobes", "Antenna gain lobes"], ["lyr_beams", "Beams"],
			["lyr_ues", "User equipment"], ["fresnel", "First Fresnel zones"]]:
		var cb := CheckBox.new()
		cb.text = str(item[1])
		cb.button_pressed = true
		cb.add_theme_font_size_override("font_size", 12)
		var key := str(item[0])
		cb.toggled.connect(func(on: bool) -> void: _set_layer(key, on))
		box.add_child(cb)
		layer_checks[key] = cb


func _set_layer(key: String, on: bool) -> void:
	if key == "fresnel":
		fresnel_on = on
		return
	for n in get_tree().get_nodes_in_group(key):
		(n as Node3D).visible = on


func _build_contrib(data: Dictionary) -> void:
	## Bars: share of every base station in the interference at the victim (the engine's contributions).
	if data.is_empty():
		return
	contrib_panel = PanelContainer.new()
	contrib_panel.add_theme_stylebox_override("panel", _plain_card())
	left_column.add_child(contrib_panel)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 3)
	contrib_panel.add_child(box)
	box.add_child(_header(str(data["title"]), box))
	var peak := 1.0
	for r in data["rows"]:
		peak = maxf(peak, float(r[1]))
	for r in data["rows"]:
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 6)
		var name_l := _label(str(r[0]), 11, Color(0.62, 0.70, 0.80, 0.95))
		name_l.custom_minimum_size = Vector2(44, 0)
		row.add_child(name_l)
		var bar := ColorRect.new()
		bar.color = Color(0.30, 0.78, 1.0, 0.9).lerp(Color(1.0, 0.55, 0.20, 0.95), float(r[1]) / peak)
		bar.custom_minimum_size = Vector2(130.0 * float(r[1]) / peak + 2.0, 8)
		var holder := Control.new()
		holder.custom_minimum_size = Vector2(134, 8)
		holder.add_child(bar)
		row.add_child(holder)
		row.add_child(_label("%.1f %%" % float(r[1]), 11, Color(0.95, 0.97, 1.0, 1.0)))
		box.add_child(row)
	if data.get("inr_db") != null:
		box.add_child(_label("Total I/N at the victim: %+.1f dB" % float(data["inr_db"]), 11, Color(0.95, 0.97, 1.0, 1.0)))


func _build_heat() -> void:
	## One transparent ground quad in the local ENU frame (+Z up, north = +Y); the texture of the active quantity.
	var half := float(heat_layers[0]["half_m"])
	var quad := QuadMesh.new()
	quad.size = Vector2(half * 2.0, half * 2.0)
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.no_depth_test = false
	mat.render_priority = 2
	quad.material = mat
	heat_node = MeshInstance3D.new()
	heat_node.name = "HeatMap"
	heat_node.mesh = quad
	heat_node.position = Vector3(0, 0, 4.0)                      # a few metres over the measured ground
	heat_node.visible = false
	heat_node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	overlay.add_child(heat_node)
	for L in heat_layers:
		var img := Image.load_from_file(str(L["png"]))
		heat_textures.append(ImageTexture.create_from_image(img) if img != null else null)


func _cycle_heat() -> void:
	if heat_layers.is_empty():
		return
	heat_idx += 1
	if heat_idx >= heat_layers.size():
		heat_idx = -1
	_show_heat()


func _show_heat() -> void:
	heat_node.visible = heat_idx >= 0
	legend_panel.visible = heat_idx >= 0
	if heat_idx < 0:
		return
	var L: Dictionary = heat_layers[heat_idx]
	((heat_node.mesh as QuadMesh).material as StandardMaterial3D).albedo_texture = heat_textures[heat_idx]
	for c in legend_panel.get_children():
		c.queue_free()
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 3)
	legend_panel.add_child(box)
	box.add_child(_header(str(L["title"]), box))
	var grad := Gradient.new()
	var stops: Array = L["stops"]
	var offs := PackedFloat32Array()
	var cols := PackedColorArray()
	for i in range(stops.size()):
		offs.append(float(i) / float(stops.size() - 1))
		cols.append(Color(str(stops[i])))
	grad.offsets = offs
	grad.colors = cols
	var gt := GradientTexture1D.new()
	gt.gradient = grad
	gt.width = 220
	var tr := TextureRect.new()
	tr.texture = gt
	tr.custom_minimum_size = Vector2(220, 10)
	tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	box.add_child(tr)
	var ends := HBoxContainer.new()
	var lo := _label("%.0f" % float(L["vmin"]), 11, Color(0.95, 0.97, 1.0, 1.0))
	var unit := _label(str(L["unit"]), 11, Color(0.62, 0.70, 0.80, 0.95))
	unit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	unit.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	var hi := _label("%.0f" % float(L["vmax"]), 11, Color(0.95, 0.97, 1.0, 1.0))
	ends.add_child(lo)
	ends.add_child(unit)
	ends.add_child(hi)
	box.add_child(ends)


func _pick_link(pos: Vector2) -> void:
	## Click a link: its card appears and the link lights up. The nearest link line within 14 px wins.
	if link_card_data.is_empty() or link_panel == null:
		return
	var best := -1
	var best_d := 14.0
	for i in range(link_card_data.size()):
		var lk: Dictionary = link_card_data[i]
		var pa := overlay.to_global(_vec(lk["a"]))
		var pb := overlay.to_global(_vec(lk["b"]))
		if cam.is_position_behind(pa) or cam.is_position_behind(pb):
			continue
		var sa := cam.unproject_position(pa)
		var sb := cam.unproject_position(pb)
		var seg := sb - sa
		var t := 0.0 if seg.length_squared() < 1e-6 else clampf((pos - sa).dot(seg) / seg.length_squared(), 0.0, 1.0)
		var d := pos.distance_to(sa + seg * t)
		if d < best_d:
			best_d = d
			best = i
	if best < 0:
		link_panel.visible = false
		if link_mark != null:
			link_mark.visible = false
		return
	var lk2: Dictionary = link_card_data[best]
	for c in link_panel.get_children():
		c.queue_free()
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 2)
	link_panel.add_child(box)
	box.add_child(_header("Link  " + str(lk2["name"]), box))
	for row in lk2["rows"]:
		var h := HBoxContainer.new()
		var k := _label(str(row[0]), 12, Color(0.62, 0.70, 0.80, 0.95))
		k.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		h.add_child(k)
		h.add_child(_label(str(row[1]), 12, Color(0.95, 0.97, 1.0, 1.0)))
		box.add_child(h)
	link_panel.visible = true
	var a := _vec(lk2["a"])
	var b := _vec(lk2["b"])
	if link_mark == null:
		link_mark = MeshInstance3D.new()
		link_mark.name = "SelectedLink"
		overlay.add_child(link_mark)
	var cyl := CylinderMesh.new()
	cyl.top_radius = 1.1
	cyl.bottom_radius = 1.1
	cyl.height = a.distance_to(b)
	cyl.radial_segments = 8
	cyl.material = _glow_material(Color(1.0, 0.95, 0.3), 0.95)
	link_mark.mesh = cyl
	link_mark.transform = Transform3D(_basis_y_to((b - a).normalized()), (a + b) * 0.5)
	link_mark.visible = true


func _style_tiles() -> void:
	## Terrain and OSM buildings come without imagery (no raster overlay is reachable from scripts): give them a
	## calm look under the sun instead of the flat default grey. Terrain earthy, OSM buildings light.
	for ti in range(tilesets.size()):
		var meshes: Array = []
		_collect_meshes(tilesets[ti], meshes)
		var terrain := (basemap != "photo") and (ti == 0)
		for mi in meshes:
			var m := mi as MeshInstance3D
			if m.has_meta("sharc_styled"):
				continue
			m.set_meta("sharc_styled", true)
			var mat := StandardMaterial3D.new()
			mat.roughness = 0.95
			mat.albedo_color = Color(0.36, 0.40, 0.30) if terrain else Color(0.86, 0.84, 0.80)
			m.material_override = mat


# ---------------------------------------------------------------------------------------------- specs card, menu
func _build_specs(sections: Array) -> void:
	## The simulation's own numbers, from the engine scene (core/godot_view.py: specs): scenario, victim, strongest link.
	if sections.is_empty():
		return
	var layer := CanvasLayer.new()
	layer.name = "SpecsLayer"
	add_child(layer)
	specs_panel = PanelContainer.new()
	specs_panel.add_theme_stylebox_override("panel", _card_style())
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 3)
	specs_panel.add_child(box)
	layer.add_child(specs_panel)
	for sec in sections:
		var sec_box := VBoxContainer.new()
		sec_box.add_theme_constant_override("separation", 3)
		box.add_child(sec_box)
		sec_box.add_child(_header(str(sec["title"]), sec_box))
		var grid := GridContainer.new()
		grid.columns = 2
		grid.add_theme_constant_override("h_separation", 18)
		grid.add_theme_constant_override("v_separation", 1)
		for row in sec["rows"]:
			var k := Label.new()
			k.text = str(row[0])
			k.add_theme_font_size_override("font_size", 12)
			k.add_theme_color_override("font_color", Color(0.62, 0.70, 0.80, 0.95))
			var v := Label.new()
			v.text = str(row[1])
			v.add_theme_font_size_override("font_size", 12)
			v.add_theme_color_override("font_color", Color(0.95, 0.97, 1.0, 1.0))
			v.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
			v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			grid.add_child(k)
			grid.add_child(v)
		sec_box.add_child(grid)
		var gap := Control.new()
		gap.custom_minimum_size = Vector2(0, 5)
		sec_box.add_child(gap)


func _build_menu() -> void:
	## Right click without dragging opens this menu (a right-button drag pans).
	get_viewport().gui_embed_subwindows = true
	menu = PopupMenu.new()
	menu.name = "ContextMenu"
	var maps := PopupMenu.new()
	maps.name = "BaseMap"
	var i := 0
	for key in BASEMAPS:
		maps.add_radio_check_item(BASEMAPS[key]["title"], i)
		maps.set_item_metadata(i, key)
		i += 1
	maps.id_pressed.connect(func(id: int) -> void: _set_basemap(str(maps.get_item_metadata(maps.get_item_index(id)))))
	menu.add_child(maps)
	menu.add_item("Reset view  (R)", 1)
	menu.add_check_item("Cinematic orbit  (C)", 2)
	menu.add_separator()
	menu.add_check_item("Links and first Fresnel zones  (L)", 3)
	menu.add_item("Fresnel scale: next  (F)", 4)
	menu.add_item("Ground heat map: next  (Y)", 8)
	menu.add_check_item("Interference by base station  (B)", 9)
	menu.add_check_item("Engine plots  (G)", 10)
	menu.add_check_item("Simulation specs  (I)", 5)
	menu.add_submenu_node_item("Base map  (M)", maps)
	menu.add_separator()
	menu.add_item("Save screenshot  (P)", 6)
	menu.add_check_item("Help  (H)", 7)
	menu.id_pressed.connect(_on_menu)
	add_child(menu)


func _open_menu(at: Vector2) -> void:
	menu.set_item_checked(menu.get_item_index(2), cine)
	menu.set_item_checked(menu.get_item_index(3), fresnel_group != null and fresnel_on)
	menu.set_item_checked(menu.get_item_index(9), contrib_panel != null and contrib_panel.visible)
	menu.set_item_checked(menu.get_item_index(10), plots_panel != null and plots_panel.visible)
	menu.set_item_checked(menu.get_item_index(5), specs_panel != null and specs_panel.visible)
	menu.set_item_checked(menu.get_item_index(7), help_open)
	var maps := menu.get_node("BaseMap") as PopupMenu
	for n in range(maps.item_count):
		maps.set_item_checked(n, str(maps.get_item_metadata(n)) == basemap)
	menu.position = Vector2i(at)
	menu.popup()


func _on_menu(id: int) -> void:
	match id:
		1: _reset_view()
		2:
			cine = not cine
			cine_t = 0.0
		3:
			fresnel_on = not fresnel_on
		4: _cycle_fresnel()
		8: _cycle_heat()
		9:
			if contrib_panel != null:
				contrib_panel.visible = not contrib_panel.visible
		10:
			if plots_panel != null:
				plots_panel.visible = not plots_panel.visible
		5:
			if specs_panel != null:
				specs_panel.visible = not specs_panel.visible
		6: _save_screenshot()
		7:
			help_open = not help_open
			hud_help_until_ms = 0
			_update_hud()


func _reset_view() -> void:
	if orbit_home.is_empty():
		return
	cine = false
	t_target = orbit_home["t"]
	t_range = orbit_home["r"]
	t_heading = orbit_home["h"]
	t_pitch = orbit_home["p"]


func _cycle_fresnel() -> void:
	if fresnel_group != null:
		_set_fresnel_exaggeration({1.0: 4.0, 4.0: 25.0}.get(fresnel_exag, 1.0))


func _cycle_basemap() -> void:
	var keys: Array = BASEMAPS.keys()
	_set_basemap(str(keys[(keys.find(basemap) + 1) % keys.size()]))


func _save_screenshot() -> void:
	var dir := ProjectSettings.globalize_path("user://screenshots")
	DirAccess.make_dir_recursive_absolute(dir)
	var path := "%s/sharc_%d.png" % [dir, Time.get_unix_time_from_system()]
	get_viewport().get_texture().get_image().save_png(path)
	print("SHARC screenshot saved: ", path)


func _tidy_credits() -> void:
	## The data providers' attribution stays on screen (the Google and Cesium terms require it); only its size and
	## place change: small, in the bottom-right corner.
	if credit == null:
		var found := find_children("*", "CesiumGDCreditSystem", true, false)
		if found.is_empty():
			return
		credit = found[0] as Control
	var vp := get_viewport().get_visible_rect().size
	# the node can be wider than its text; pin the visual bottom-right corner to the viewport corner instead
	var s := 0.46
	var cur := credit.scale.x
	# union of the children in the node's own (unscaled) coordinates: global offsets already carry the current scale
	var r := Rect2(Vector2.ZERO, credit.size)
	for c in credit.find_children("*", "Control", true, false):
		var cc := c as Control
		r = r.merge(Rect2((cc.global_position - credit.global_position) / maxf(cur, 0.01), cc.size))
	credit.scale = Vector2(s, s)
	credit.pivot_offset = Vector2.ZERO
	credit.modulate = Color(1, 1, 1, 0.7)
	credit.position = Vector2(vp.x - 6.0, vp.y - 4.0) - r.end * s


# ---------------------------------------------------------------------------------------------- ground
func _collect_meshes(node: Node, out: Array) -> void:
	for c in node.get_children():
		if c is MeshInstance3D and (c as MeshInstance3D).is_visible_in_tree() and (c as MeshInstance3D).mesh != null:
			out.append(c)
		_collect_meshes(c, out)


func _measure_ground() -> void:
	## The engine scene sits at the reference altitude of the study, the photogrammetry at the real ground: lift the
	## overlay to the ground. Vertical physics rays are cast on the loaded tiles at the reference and on a ring of 40 m;
	## the lowest of the highest hits is the ground (rooftops and trees are hit first, so the plain maximum would not
	## be). Tiles near the reference get a trimesh collider the first time (a handful per call, so the view never stalls).
	var meshes: Array = []
	for ts in tilesets:
		_collect_meshes(ts, meshes)
	if meshes.is_empty():
		# no tile mesh yet
		return
	var base := Transform3D(A * enu_to_ecef, A * Vector3(float(ref_ecef[0]) - float(origin_ecef[0]),
			float(ref_ecef[1]) - float(origin_ecef[1]), float(ref_ecef[2]) - float(origin_ecef[2])))
	var inv_base := base.affine_inverse()
	var d_w: Vector3 = (base.basis * Vector3(0, 0, -1)).normalized()
	var built := 0
	for mi in meshes:
		var m := mi as MeshInstance3D
		if m.has_node("SharcGround") or built >= 20:
			continue
		var inv := m.global_transform.affine_inverse()
		var o_l: Vector3 = inv * (base * Vector3(0, 0, 900.0))
		var d_l: Vector3 = (inv.basis * d_w).normalized()
		if not m.get_aabb().grow(60.0).intersects_segment(o_l, o_l + d_l * 1800.0):
			continue
		var body := StaticBody3D.new()
		body.name = "SharcGround"
		body.collision_layer = GROUND_LAYER
		body.collision_mask = 0
		var shape := CollisionShape3D.new()
		shape.shape = m.mesh.create_trimesh_shape()
		body.add_child(shape)
		m.add_child(body)
		built += 1
	var space := get_world_3d().direct_space_state
	var heights: Array = []
	for k in range(9):
		var ring := Vector2.ZERO if k == 0 else Vector2.from_angle(TAU * (k - 1) / 8.0) * 40.0
		var o_w: Vector3 = base * Vector3(ring.x, ring.y, 900.0)
		var q := PhysicsRayQueryParameters3D.create(o_w, o_w + d_w * 1800.0, GROUND_LAYER)
		var hit := space.intersect_ray(q)
		if not hit.is_empty():
			heights.append((inv_base * (hit["position"] as Vector3)).z)
	ground_tries += 1
	if heights.size() < (5 if ground_tries < 15 else 3):                 # after ~15 s settle for what the tiles give
		return
	# the ground is the mean of the three lowest hits (a single low hit can be a ditch or a lake, a high one a roof);
	# once seven of nine rays agree the value is kept (it changed from run to run while tiles were still coming in)
	heights.sort()
	var n_low := mini(3, heights.size())
	var h := 0.0
	for k in range(n_low):
		h += float(heights[k])
	h /= float(n_low)
	ground_ok = heights.size() >= 7 or ground_tries >= 15
	if absf(h - ground_h) > 0.25:
		ground_h = h
		_place_overlay()
		print("SHARC ground lift: %.1f m above the reference altitude (%d of 9 rays hit, %d tile meshes)" % [h, heights.size(), meshes.size()])


# ---------------------------------------------------------------------------------------------- HUD
func _build_hud() -> void:
	## A small card in the top-left corner (status), and a help card that opens with H (and for the first seconds).
	var layer := CanvasLayer.new()
	add_child(layer)
	var box := VBoxContainer.new()
	box.position = Vector2(14, 12)
	box.add_theme_constant_override("separation", 6)
	layer.add_child(box)
	hud = _hud_label(box, 13)
	hud_help = _hud_label(box, 12)
	hud_help_until_ms = Time.get_ticks_msec() + 9000
	_update_hud()


func _card_style() -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.05, 0.07, 0.10, 0.55)
	style.set_corner_radius_all(8)
	style.content_margin_left = 12
	style.content_margin_right = 12
	style.content_margin_top = 7
	style.content_margin_bottom = 7
	style.border_width_left = 3
	style.border_color = Color(0.30, 0.78, 1.0, 0.9)
	return style


func _hud_label(parent: Control, size: int) -> Label:
	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", _card_style())
	var label := Label.new()
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", Color(0.93, 0.96, 1.0, 0.95))
	panel.add_child(label)
	parent.add_child(panel)
	label.set_meta("panel", panel)
	return label


func _update_hud() -> void:
	var tiles := 0
	for ts in tilesets:
		tiles += (ts as Node).get_child_count()
	var line := "SHARC  ·  Godot 4"
	line += "  ·  %s  ·  %d tiles" % [BASEMAPS[basemap]["title"], tiles] if tileset != null else "  ·  engine scene only (no ion token)"
	if orbit:
		line += "\n%.0f m  ·  heading %.0f°  ·  pitch %.0f°" % [orbit_range, orbit_heading, orbit_pitch]
		line += "  ·  Fresnel ×%s" % ("1 (true scale)" if fresnel_exag == 1.0 else "%.0f" % fresnel_exag)
		line += "  ·  H: help"
	hud.text = line
	if specs_panel != null:
		# a short view (the Preview tab) gets a smaller card, so it never covers the attribution in the corner
		var vp_s := get_viewport().get_visible_rect().size
		var k := clampf((vp_s.y - 70.0) / maxf(specs_panel.size.y + 12.0, 1.0), 0.55, 1.0)
		specs_panel.pivot_offset = Vector2(specs_panel.size.x, 0.0)
		specs_panel.scale = Vector2(k, k)
		specs_panel.position = Vector2(vp_s.x - specs_panel.size.x - 14.0, 12.0)
	var vp := get_viewport().get_visible_rect().size
	var lift := 14.0
	if plots_panel != null:                    # engine plots along the bottom edge (G), left of the attribution
		var ptex := plots_panel.get_meta("tex") as TextureRect
		var w := minf(vp.x * 0.74, 1100.0)
		ptex.custom_minimum_size = Vector2(w, w / float(ptex.get_meta("aspect")))
		plots_panel.size = Vector2.ZERO
		plots_panel.position = Vector2(14.0, vp.y - plots_panel.size.y - 14.0)
		if plots_panel.visible:
			lift += plots_panel.size.y + 10.0
	if legend_panel != null:
		legend_panel.position = Vector2(14.0, vp.y - legend_panel.size.y - lift)
	_tidy_credits()
	var show_help := orbit and (help_open or Time.get_ticks_msec() < hud_help_until_ms)
	hud_help.get_meta("panel").visible = show_help
	hud_help.text = "Left drag  orbit\nRight / middle drag  pan\nWheel  zoom\nR  reset view\nC  cinematic orbit" \
		+ ("  (on)" if cine else "") + "\nL  links and first Fresnel zones\nF  Fresnel scale: true (×1), ×4, ×25\nY  ground heat map\nB  interference by base station   G  engine plots\nClick a link  its link budget\nM  base map   I  specs   P  screenshot\nH  hide this help"


# ---------------------------------------------------------------------------------------------- light and sky
func _build_world(sun_cfg: Dictionary) -> void:
	env = Environment.new()
	env.background_mode = Environment.BG_SKY
	var sky := Sky.new()
	var sky_mat := PhysicalSkyMaterial.new()                     # Rayleigh + Mie scattering driven by the sun light
	sky_mat.rayleigh_coefficient = 2.2
	sky_mat.rayleigh_color = Color(0.30, 0.45, 0.78)
	sky_mat.mie_coefficient = 0.006
	sky_mat.mie_eccentricity = 0.8
	sky_mat.mie_color = Color(0.85, 0.80, 0.72)
	sky_mat.turbidity = 9.0
	sky_mat.sun_disk_scale = 1.0
	sky_mat.ground_color = Color(0.45, 0.50, 0.55)
	sky_mat.energy_multiplier = 1.4
	sky.sky_material = sky_mat
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.7
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	env.tonemap_white = 6.0
	env.ssao_enabled = true
	env.ssao_radius = 6.0
	env.ssao_intensity = 1.6
	env.fog_enabled = true                                       # aerial perspective: distant tiles fade into the sky
	env.fog_light_color = Color(0.70, 0.78, 0.90)
	env.fog_density = 0.00002                                    # follows the camera range (see _apply_orbit)
	env.fog_sky_affect = 0.0
	env.fog_aerial_perspective = 0.35
	env.adjustment_enabled = true
	env.adjustment_saturation = 1.12
	env.adjustment_contrast = 1.06
	env.glow_enabled = true
	env.glow_intensity = 0.9
	env.glow_bloom = 0.08
	env.glow_hdr_threshold = 1.1
	get_viewport().msaa_3d = Viewport.MSAA_4X
	get_viewport().screen_space_aa = Viewport.SCREEN_SPACE_AA_FXAA
	var we := WorldEnvironment.new()
	we.environment = env
	add_child(we)
	sun = DirectionalLight3D.new()
	sun.name = "Sun"
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 6000.0
	sun.directional_shadow_mode = DirectionalLight3D.SHADOW_PARALLEL_4_SPLITS
	sun.light_energy = 2.4
	sun.light_color = Color(1.0, 0.92, 0.80)                     # warm, low sun
	sun.light_angular_distance = 0.6                             # soft shadow edges
	sun.light_volumetric_fog_energy = 1.6
	add_child(sun)
	var az := deg_to_rad(float(sun_cfg.get("az_deg", 45.0)))     # counter-clockwise from East, as the engine
	var el := deg_to_rad(minf(float(sun_cfg.get("el_deg", 50.0)), 30.0))   # golden hour: the sun is not part of the study
	var attrs := CameraAttributesPractical.new()                 # soft far blur, tilt-shift feel on distant tiles
	attrs.dof_blur_far_enabled = true
	attrs.dof_blur_far_distance = 7000.0
	attrs.dof_blur_far_transition = 6000.0
	attrs.dof_blur_amount = 0.04
	attrs.auto_exposure_enabled = false
	cam.attributes = attrs
	dof_attrs = attrs
	var to_sun_enu := Vector3(cos(el) * cos(az), cos(el) * sin(az), sin(el))
	var to_sun := (A * enu_to_ecef) * to_sun_enu
	sun.global_transform = Transform3D(Basis.looking_at(-to_sun, (A * enu_to_ecef) * Vector3(0, 0, 1)), Vector3.ZERO)


# ---------------------------------------------------------------------------------------------- engine scene
func _build_overlay(scene: Dictionary) -> void:
	for m in scene.get("models", []):
		var node := _load_glb(str(m["glb"]))
		if node == null:
			continue
		node.name = str(m.get("name", "model"))
		node.add_to_group("lyr_lobes" if node.name.begins_with("Gain lobe") else "lyr_bs")
		var s := float(m.get("scale", 1.0))
		node.transform = Transform3D(_basis(m["basis"]).scaled(Vector3(s, s, s)), _vec(m["enu"]))
		overlay.add_child(node)
	for seg in scene.get("segments", []):
		var sn := _segment(seg)
		sn.add_to_group("lyr_beams")
		overlay.add_child(sn)
	for p in scene.get("points", []):
		var pn := _point(p)
		pn.add_to_group("lyr_ues")
		overlay.add_child(pn)
	fresnel_group = Node3D.new()
	fresnel_group.name = "FresnelZones"
	overlay.add_child(fresnel_group)
	for f in scene.get("fresnel", []):
		fresnel_group.add_child(_fresnel(f))
	_set_fresnel_exaggeration(fresnel_exag)


func _fresnel(f: Dictionary) -> Node3D:
	## Link a -> b (ENU [m]) drawn as a thin SNR-coloured line inside its first Fresnel zone: the prolate spheroid
	## |aP| + |Pb| = d + lambda / 2 (foci a and b; semi-axes "half_m" along the link, "radius_m" across), true scale
	## unless the radii are exaggerated (F).
	var a := _vec(f["a"])
	var b := _vec(f["b"])
	var color := _color(f["rgba"])
	var d := a.distance_to(b)
	var holder := Node3D.new()
	holder.name = str(f.get("name", "link"))
	holder.transform = Transform3D(_basis_y_to((b - a).normalized()), (a + b) * 0.5)
	var line := CylinderMesh.new()
	line.top_radius = 0.25
	line.bottom_radius = 0.25
	line.height = d
	line.radial_segments = 6
	line.rings = 1
	line.material = _glow_material(color, 0.95)
	var li := MeshInstance3D.new()
	li.mesh = line
	holder.add_child(li)
	var zone := SphereMesh.new()
	zone.radius = 1.0
	zone.height = 2.0
	zone.radial_segments = 48
	zone.rings = 24
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.albedo_color = Color(color.r, color.g, color.b, 0.04)
	mat.rim_enabled = true
	mat.rim = 1.0
	mat.rim_tint = 0.0
	zone.material = mat
	var zi := MeshInstance3D.new()
	zi.name = "Zone"
	zi.mesh = zone
	zi.set_meta("r", float(f["radius_m"]))
	var half := float(f.get("half_m", d * 0.5))                  # semi-major (d + lambda / 2) / 2: foci on a and b
	zi.set_meta("half", half)
	zi.set_meta("lambda", float(f.get("lambda_m", 0.0)))
	zi.set_meta("dist", float(f.get("dist_m", d)))
	zi.set_meta("foci", [a, b])
	zi.scale = Vector3(float(f["radius_m"]), half, float(f["radius_m"]))
	holder.add_child(zi)
	return holder


func _fresnel_selftest() -> void:
	## Check of the drawn meshes at true scale. Placement: each zone is centred on the middle of its link with its
	## long axis along the link. Shape, in the zone's own frame (small coordinates, so float32 noise stays near 1e-5 m):
	## every sampled surface point P must satisfy |AP| + |PB| - |AB| = lambda / 2 with A and B the link ends, and the
	## tips must lie lambda / 4 beyond A and B. Errors below ~2e-3 of lambda / 2 are float32 rounding of the check.
	_set_fresnel_exaggeration(1.0)
	var worst_path := 0.0
	var worst_tip := 0.0
	var worst_centre := 0.0
	var worst_axis := 0.0
	var checked := 0
	for holder in fresnel_group.get_children():
		var zi := holder.get_node("Zone") as MeshInstance3D
		var foci: Array = zi.get_meta("foci")
		var lam: float = zi.get_meta("lambda")
		if lam <= 0.0:
			continue
		var node := holder as Node3D
		var link: Vector3 = (foci[1] as Vector3) - (foci[0] as Vector3)
		var d := link.length()
		worst_centre = maxf(worst_centre, node.transform.origin.distance_to(((foci[0] as Vector3) + (foci[1] as Vector3)) * 0.5))
		worst_axis = maxf(worst_axis, node.transform.basis.y.angle_to(link))
		var dd: float = zi.get_meta("dist")                       # 64-bit link length from the scene file
		var sx := zi.scale.x
		var sy := zi.scale.y
		worst_tip = maxf(worst_tip, absf(sy - 0.5 * (dd + lam * 0.5)))   # semi-major = (d + lambda / 2) / 2; tips are lambda/4 beyond the ends
		for ti in range(0, 9):
			for pi in range(0, 8):
				var th := PI * ti / 8.0
				var ph := TAU * pi / 8.0
				var px := sx * sin(th) * cos(ph)                        # 64-bit scalars: only the drawn scales matter
				var py := sy * cos(th)
				var pz := sx * sin(th) * sin(ph)
				var diff := sqrt(px * px + pow(py + dd * 0.5, 2) + pz * pz) + sqrt(px * px + pow(py - dd * 0.5, 2) + pz * pz) - dd
				worst_path = maxf(worst_path, absf(diff - lam * 0.5) / (lam * 0.5))
		checked += 1
	print("SHARC fresnel selftest: %d zones; centre error %.6f m, axis error %.6f rad, tip error %.6f m (tips lambda/4 beyond the ends), worst path-difference error %.6f of lambda/2" % [checked, worst_centre, worst_axis, worst_tip, worst_path])
	_set_fresnel_exaggeration(1.0)


func _set_fresnel_exaggeration(k: float) -> void:
	fresnel_exag = k
	for holder in fresnel_group.get_children():
		var zi := holder.get_node("Zone") as MeshInstance3D
		var r: float = zi.get_meta("r") * k
		zi.scale = Vector3(r, zi.get_meta("half"), r)


func _load_glb(path: String) -> Node3D:
	var doc := GLTFDocument.new()
	var state := GLTFState.new()
	var err := doc.append_from_file(path, state)
	if err != OK:
		push_warning("SHARC: cannot read %s (error %d)" % [path, err])
		return null
	return doc.generate_scene(state) as Node3D


func _segment(seg: Dictionary) -> Node3D:
	## Beam axis from "a" to "b" (ENU [m]) as a thin glowing tube, with particles running from the base station to
	## the UE (a tracer: it shows the beam and the UE it serves; it is not a propagation result).
	var a := _vec(seg["a"])
	var b := _vec(seg["b"])
	var color := _color(seg["rgba"])
	var length := a.distance_to(b)
	var holder := Node3D.new()
	holder.name = str(seg.get("name", "beam"))
	holder.transform = Transform3D(_basis_y_to((b - a).normalized()), a)
	var tube := CylinderMesh.new()
	tube.top_radius = float(seg.get("radius_m", 0.8))
	tube.bottom_radius = tube.top_radius
	tube.height = length
	tube.radial_segments = 8
	tube.rings = 1
	tube.material = _glow_material(color, 0.55 if bool(seg.get("dashed", false)) else 0.9)
	var mi := MeshInstance3D.new()
	mi.mesh = tube
	mi.position = Vector3(0, length * 0.5, 0)
	holder.add_child(mi)
	var particles := GPUParticles3D.new()
	var pm := ParticleProcessMaterial.new()
	pm.direction = Vector3(0, 1, 0)
	pm.spread = 0.0
	pm.gravity = Vector3.ZERO
	pm.initial_velocity_min = length / 1.6
	pm.initial_velocity_max = length / 1.6
	particles.process_material = pm
	particles.lifetime = 1.6
	particles.amount = 12
	particles.local_coords = true
	var dot := SphereMesh.new()
	dot.radius = tube.top_radius * 2.2
	dot.height = dot.radius * 2.0
	dot.material = _glow_material(color.lightened(0.3), 1.0)
	particles.draw_pass_1 = dot
	particles.visibility_aabb = AABB(Vector3(-5, -1, -5), Vector3(10, length + 2, 10))
	holder.add_child(particles)
	return holder


func _point(p: Dictionary) -> Node3D:
	var mesh := SphereMesh.new()
	mesh.radius = float(p.get("radius_m", 2.0))
	mesh.height = mesh.radius * 2.0
	mesh.material = _glow_material(_color(p["rgba"]), 1.0)
	var mi := MeshInstance3D.new()
	mi.name = str(p.get("name", "point"))
	mi.mesh = mesh
	mi.position = _vec(p["enu"])
	return mi


func _glow_material(color: Color, alpha: float) -> StandardMaterial3D:
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.albedo_color = Color(color.r, color.g, color.b, alpha)
	if alpha < 1.0:
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.emission_enabled = true
	mat.emission = color
	mat.emission_energy_multiplier = 1.5
	return mat


# ---------------------------------------------------------------------------------------------- GUI link
func _poll_socket() -> void:
	if not args.has("port"):
		return
	peer.poll()
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return
	var n := peer.get_available_bytes()
	if n <= 0:
		return
	inbox += peer.get_utf8_string(n)
	var cut := inbox.find("\n")
	while cut >= 0:
		var msg = JSON.parse_string(inbox.substr(0, cut))
		inbox = inbox.substr(cut + 1)
		if typeof(msg) == TYPE_DICTIONARY:
			match str(msg.get("type", "")):
				"ui":
					_apply_ui(msg)
				"camera":
					if not orbit:
						apply_camera(msg)
				"quit":
					get_tree().quit()
		cut = inbox.find("\n")


func tiles_loaded() -> int:
	var n := 0
	for ts in tilesets:
		n += (ts as Node).get_child_count()
	return n


func _maybe_shot() -> void:
	if Time.get_ticks_msec() - started_ms < int(float(args.get("shot-after", "25")) * 1000.0):
		return
	shot_taken = true
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	img.save_png(str(args["shot"]))
	print("SHARC shot saved: ", args["shot"], " tiles=", tiles_loaded())
	get_tree().quit()


func _forget_token() -> void:
	if FileAccess.file_exists(TOKEN_CACHE):
		DirAccess.remove_absolute(ProjectSettings.globalize_path(TOKEN_CACHE))


# ---------------------------------------------------------------------------------------------- helpers
func _parse_args(list: PackedStringArray) -> Dictionary:
	var out := {}
	var i := 0
	while i < list.size():
		if list[i].begins_with("--") and i + 1 < list.size():
			out[list[i].substr(2)] = list[i + 1]
			i += 2
		else:
			i += 1
	return out


func _read_json(path: String) -> Dictionary:
	if path == "" or not FileAccess.file_exists(path):
		push_warning("SHARC: no scene file (%s)" % path)
		return {}
	var data = JSON.parse_string(FileAccess.get_file_as_string(path))
	return data if typeof(data) == TYPE_DICTIONARY else {}


func _vec(v) -> Vector3:
	return Vector3(float(v[0]), float(v[1]), float(v[2]))


func _basis(cols) -> Basis:
	## Columns given as [[x...], [y...], [z...]].
	return Basis(_vec(cols[0]), _vec(cols[1]), _vec(cols[2]))


func _color(c) -> Color:
	return Color(float(c[0]), float(c[1]), float(c[2]), float(c[3]) if c.size() > 3 else 1.0)


func _basis_y_to(dir: Vector3) -> Basis:
	## Right-handed orthonormal basis whose +Y is `dir`.
	var helper := Vector3(0, 0, 1) if absf(dir.z) < 0.9 else Vector3(1, 0, 0)
	var x := helper.cross(dir).normalized()
	var z := x.cross(dir).normalized()
	return Basis(x, dir, z)
