CREATE DATABASE IF NOT EXISTS `DNV_KHO`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE `DNV_KHO`;

CREATE TABLE IF NOT EXISTS `user` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `username` VARCHAR(80) NOT NULL,
  `password_hash` VARCHAR(255) NOT NULL,
  `role` VARCHAR(20) NOT NULL DEFAULT 'staff',
  `active` BOOLEAN NOT NULL DEFAULT TRUE,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_user_username` (`username`),
  CONSTRAINT `ck_user_username_nonempty` CHECK (CHAR_LENGTH(TRIM(`username`)) > 0),
  CONSTRAINT `ck_user_role` CHECK (`role` IN ('admin', 'staff'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT INTO `user` (`username`, `password_hash`, `role`, `active`)
VALUES (
  'admin',
  'pbkdf2:sha256:600000$jH2bl1B84pyKl4yx$d165be18725b6994794b3be3baab89800b8de2d5cca2a350cad0b7b06cb2bb76',
  'admin',
  TRUE
)
ON DUPLICATE KEY UPDATE `username` = `username`;

CREATE TABLE IF NOT EXISTS `category` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `name` VARCHAR(120) NOT NULL,
  `note` VARCHAR(255) NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_category_name` (`name`),
  CONSTRAINT `ck_category_name_nonempty` CHECK (CHAR_LENGTH(TRIM(`name`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `warehouse` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `code` VARCHAR(40) NOT NULL,
  `name` VARCHAR(120) NOT NULL,
  `location` VARCHAR(255) NULL,
  `active` BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_warehouse_code` (`code`),
  CONSTRAINT `ck_warehouse_code_nonempty` CHECK (CHAR_LENGTH(TRIM(`code`)) > 0),
  CONSTRAINT `ck_warehouse_name_nonempty` CHECK (CHAR_LENGTH(TRIM(`name`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `contact` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `name` VARCHAR(160) NOT NULL,
  `kind` VARCHAR(20) NOT NULL,
  `phone` VARCHAR(40) NULL,
  `email` VARCHAR(120) NULL,
  `address` VARCHAR(255) NULL,
  `active` BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (`id`),
  CONSTRAINT `ck_contact_kind` CHECK (`kind` IN ('supplier', 'customer')),
  CONSTRAINT `ck_contact_name_nonempty` CHECK (CHAR_LENGTH(TRIM(`name`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `product` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `sku` VARCHAR(80) NOT NULL,
  `name` VARCHAR(180) NOT NULL,
  `unit` VARCHAR(40) NOT NULL DEFAULT 'cái',
  `min_stock` DECIMAL(14,3) NOT NULL DEFAULT 5,
  `category_id` INT NULL,
  `active` BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_product_sku` (`sku`),
  KEY `ix_product_category_id` (`category_id`),
  CONSTRAINT `fk_product_category` FOREIGN KEY (`category_id`)
    REFERENCES `category` (`id`),
  CONSTRAINT `ck_product_min_stock_range`
    CHECK (`min_stock` >= 0 AND `min_stock` <= 99999999999.999),
  CONSTRAINT `ck_product_sku_nonempty` CHECK (CHAR_LENGTH(TRIM(`sku`)) > 0),
  CONSTRAINT `ck_product_name_nonempty` CHECK (CHAR_LENGTH(TRIM(`name`)) > 0),
  CONSTRAINT `ck_product_unit_nonempty` CHECK (CHAR_LENGTH(TRIM(`unit`)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `stock_level` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `product_id` INT NOT NULL,
  `warehouse_id` INT NOT NULL,
  `quantity` DECIMAL(14,3) NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_stock_product_warehouse` (`product_id`, `warehouse_id`),
  KEY `ix_stock_level_warehouse_id` (`warehouse_id`),
  CONSTRAINT `fk_stock_level_product` FOREIGN KEY (`product_id`)
    REFERENCES `product` (`id`),
  CONSTRAINT `fk_stock_level_warehouse` FOREIGN KEY (`warehouse_id`)
    REFERENCES `warehouse` (`id`),
  CONSTRAINT `ck_stock_quantity_range`
    CHECK (`quantity` >= 0 AND `quantity` <= 99999999999.999)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `stock_movement` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `reference` VARCHAR(32) NOT NULL,
  `kind` VARCHAR(20) NOT NULL,
  `product_id` INT NOT NULL,
  `quantity` DECIMAL(14,3) NOT NULL,
  `from_warehouse_id` INT NULL,
  `to_warehouse_id` INT NULL,
  `contact_id` INT NULL,
  `note` VARCHAR(500) NULL,
  `created_by` INT NOT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_stock_movement_reference` (`reference`),
  KEY `ix_stock_movement_product_id` (`product_id`),
  KEY `ix_stock_movement_from_warehouse_id` (`from_warehouse_id`),
  KEY `ix_stock_movement_to_warehouse_id` (`to_warehouse_id`),
  KEY `ix_stock_movement_contact_id` (`contact_id`),
  KEY `ix_stock_movement_created_by` (`created_by`),
  CONSTRAINT `fk_stock_movement_product` FOREIGN KEY (`product_id`)
    REFERENCES `product` (`id`),
  CONSTRAINT `fk_stock_movement_from_warehouse` FOREIGN KEY (`from_warehouse_id`)
    REFERENCES `warehouse` (`id`),
  CONSTRAINT `fk_stock_movement_to_warehouse` FOREIGN KEY (`to_warehouse_id`)
    REFERENCES `warehouse` (`id`),
  CONSTRAINT `fk_stock_movement_contact` FOREIGN KEY (`contact_id`)
    REFERENCES `contact` (`id`),
  CONSTRAINT `fk_stock_movement_creator` FOREIGN KEY (`created_by`)
    REFERENCES `user` (`id`),
  CONSTRAINT `ck_movement_positive` CHECK (`quantity` > 0),
  CONSTRAINT `ck_movement_quantity_max` CHECK (`quantity` <= 99999999999.999),
  CONSTRAINT `ck_movement_kind`
    CHECK (`kind` IN ('receipt', 'issue', 'transfer', 'adjustment_in', 'adjustment_out')),
  CONSTRAINT `ck_movement_warehouse_direction` CHECK (
    (`kind` IN ('receipt', 'adjustment_in')
      AND `from_warehouse_id` IS NULL AND `to_warehouse_id` IS NOT NULL)
    OR (`kind` IN ('issue', 'adjustment_out')
      AND `from_warehouse_id` IS NOT NULL AND `to_warehouse_id` IS NULL)
    OR (`kind` = 'transfer'
      AND `from_warehouse_id` IS NOT NULL AND `to_warehouse_id` IS NOT NULL
      AND `from_warehouse_id` <> `to_warehouse_id`)
  )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
