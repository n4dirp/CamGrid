# Changelog

## [1.9.0] - 2026-12-25

### Added
- Added a presets menu to the camera grid panel for saving, applying, and removing camera grid setting presets
- Added an Overlay Resolution option that renders camera previews at a higher resolution so viewport overlay elements appear smaller when overlays are shown
- Added a filter button before the camera switcher in the grid overlay that opens a menu to pick the camera source collection
- Added dynamic sizing for label mode tiles, which now size to fit the camera name up to a maximum width
- Added a Position option for the info text so it can be shown above the panel instead of below it
- Added a Type option for the info text that shows whether the active camera is perspective, orthographic, or panoramic
- Added a Camera Buttons option to show or hide the camera buttons used to switch cameras, keeping the info text visible when all buttons are hidden
- Added a camera list button to the grid overlay that opens a menu to switch directly to any camera
- Added a Collection Bar option that labels each run of camera tiles sharing a collection with the collection name
- Added an add-camera button to the grid overlay that captures the current viewport view as a new camera
- Added a Show by Default option to open the grid automatically in newly opened 3D Viewport areas
- Added a double-click gesture to rename a camera in the grid
- Added a Multi-line option that splits the info text into one line per item when the text is shown above the panel
- Added a Show Info Text option that hides the info text without deselecting each item
- Added a Generate in Rendered Mode option that can be disabled to skip preview thumbnail generation while the viewport uses Rendered shading, avoiding render engine resyncs; pressing F5 still forces previews to regenerate

### Changed
- Center alignment now shifts the grid to fit the available viewport space instead of shrinking it when a toolbar or sidebar is open
- The camera grid now scrolls by pixels instead of whole rows, so dragging the scrollbar glides smoothly and rows slide into view clipped at the panel edge instead of snapping row by row

### Removed
- Removed the Always / Skip Rendered Mode option next to Auto Refresh; changed-camera previews now skip auto-refresh whenever every 3D Viewport uses Rendered shading

### Fixed
- Fixed the viewport staying in Solid shading with overlays hidden after the grid rendered camera previews
- Fixed camera previews reloading for every camera whenever one camera was renamed, added, or removed
- Fixed camera previews flickering and re-rendering endlessly when several 3D Viewports show the grid
- Fixed camera previews not updating after changing a camera's type, field of view, or sensor settings
- Fixed status badges on camera tiles cutting off text

## [1.8.0] - 2026-10-28

### Added
- Added support for Blender 4.5 LTS; the add-on now runs on Blender 4.5 and newer

## [1.7.0] - 2026-10-25

### Added
- Added local view support: the grid now lists isolated cameras by default and falls back to all cameras when none are isolated
- Added a Follow Local View option to the Filter section
- Added a dark version of the add-on icon for light Blender themes

### Fixed
- Fixed the grid disappearing in local view while still responding to clicks

## [1.6.1] - 2026-10-01

### Added
- Added a custom Camera Grid icon for the add-on, the viewport header button, and the sidebar panel

### Changed
- Camera names in Thumbnails mode and the info line below the grid now use the same outlined text style as Blender's viewport overlay text, keeping them readable over previews and viewport backgrounds

## [1.6.0] - 2026-09-26

### Added
- Added a Limit Frame Size option to Frame Camera so the framed camera never zooms larger than a custom width and height

## [1.5.0] - 2026-09-23

### Added
- Added Header, Toolbar and Sidebar toggles to reserve margin in Frame Camera
- Added animation and constraint status icons on camera tiles

### Fixed
- Fixed stale camera previews showing after opening a different blend file with matching camera names

## [1.4.0] - 2026-08-15

### Added
- Added a master opacity option to control the overall transparency of the grid overlay
- Added Ctrl+Shift+1/2/3 shortcuts to switch between the Dots, Labels, and Thumbnails display modes
- Added camera info fields with individual toggles for Lens, Sensor, DoF, Clip, Name, and Count.
- Auto-refresh camera preview thumbnails when camera data changes, with a configurable debounce delay

### Changed
- Cameras now fill the grid from top to bottom
- Lens display now respects the camera's lens unit (millimeters or field of view)

## [1.3.1] - 2026-08-14

### Fixed
- Fixed the active camera border color to use Blender's selection colors (selected vs. selected+active)

## [1.3.0] - 2026-07-30

### Added
- Global keyboard shortcuts for Camera Grid (Toogle panel: Shift+Alt+C, Frame Camera: Shift+Home)
- Added a "Panel Location" option to place grid controls in the 3D viewport header or the right sidebar

## [1.2.1] - 2026-07-21

### Fixed
- Fixed the camera grid panel interaction in new windows

## [1.2.0] - 2026-06-27

### Added
- Support multiple simultaneous viewports in Camera Grid

## [1.1.0] - 2026-06-17

### Added
- Added camera framing options and moved into the popup panel
- Add collection filtering to include only collections with cameras
- Introduce grid-specific framing options and Escape key interaction

### Improved
- Reorganize main UI into collapsible panels for better layout management
- Optimized theme compatibility, UI scaling, and viewport grid rendering/styling
