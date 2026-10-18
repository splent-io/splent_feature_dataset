const path = require('path');

// webpack runs from the product root and a feature cannot add to the
// product's node_modules, so the packages these scripts import (TinyMCE and
// Mustache, at the versions uvlhub's lockfile pinned) ship in assets/vendor/npm
// and are resolved from there first. TinyMCE's runtime files (skins, icons,
// themes, plugins, models) are served straight from that folder under
// /dataset/dist by the dist_asset route, which uvlhub filled with
// copy-webpack-plugin instead.
module.exports = {
  entry: path.resolve(__dirname, './scripts.js'),
  output: {
    filename: 'dataset.bundle.js',
    path: path.resolve(__dirname, '../dist'),
  },
  resolve: {
    modules: [path.resolve(__dirname, '../vendor/npm'), 'node_modules'],
    fallback: {},
  },
  mode: 'development',
};
