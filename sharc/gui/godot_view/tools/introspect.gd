extends SceneTree
# Prints the API of the 3D Tiles for Godot classes (run: godot --headless --path . --script res://tools/introspect.gd).
func _init():
	for cls in ["CesiumGDConfig", "CesiumGeoreference", "Cesium3DTileset", "CesiumIonRasterOverlay", "GeoreferencedMesh", "Cesium3DTile", "CesiumGDCreditSystem"]:
		var ok := ClassDB.class_exists(cls)
		print("== ", cls, " exists=", ok, " parent=", ClassDB.get_parent_class(cls) if ok else "")
		if not ok:
			continue
		for p in ClassDB.class_get_property_list(cls, true):
			print("  prop ", p.name, " type=", p.type, " hint=", p.hint_string)
		for m in ClassDB.class_get_method_list(cls, true):
			var args := []
			for a in m.args:
				args.append(a.name)
			print("  meth ", m.name, "(", ", ".join(args), ")")
		for e in ClassDB.class_get_enum_list(cls, true):
			print("  enum ", e, " ", ClassDB.class_get_enum_constants(cls, e, true))
	quit()
